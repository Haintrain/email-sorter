"""What the app remembers between runs, in one SQLite file."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import config as cfg

FILE = "state.db"  # in the data folder

# Each entry takes the file one version further. Never change one that has been released: add another.
# The first is as it is because files from before 0.7 have no version, but may have any part of it.
MIGRATIONS = (
    """
CREATE TABLE IF NOT EXISTS sorted (
    msgid INTEGER PRIMARY KEY, sender TEXT, subject TEXT, type TEXT, importance TEXT, at REAL,
    summary TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS corrections (
    msgid INTEGER PRIMARY KEY, sender TEXT, subject TEXT, type TEXT, importance TEXT, at REAL);
CREATE TABLE IF NOT EXISTS senders (
    address TEXT PRIMARY KEY, name TEXT, status TEXT, detail TEXT, received INTEGER, opened INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS hidden (msgid INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS usage (at REAL, emails INTEGER, input INTEGER, output INTEGER);
CREATE TABLE IF NOT EXISTS history (
    msgid INTEGER PRIMARY KEY, sender TEXT, name TEXT, at REAL, seen INTEGER);
CREATE TABLE IF NOT EXISTS opens (
    msgid INTEGER PRIMARY KEY, uid INTEGER, sender TEXT, arrived REAL, opened REAL, timed INTEGER);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
""",
    "CREATE TABLE requests (at REAL);",  # unsubscribe requests, for the daily limit
)
VERSION = len(MIGRATIONS)
BACKUPS = "backups"  # the folder next to the file

# Sender statuses. The first three are final until the user changes their mind.
KEEP = "keep"
UNSUBSCRIBED = "unsubscribed"
MANUAL = "manual"  # needs a person to open a link
SUGGESTED = "suggested"
IN_USE = "in_use"
FAILED = "failed"


def copy(source: Path | str, target: Path | str) -> None:
    """Copy a whole file into another, which may be in use."""
    with closing(sqlite3.connect(source, timeout=30)) as old, closing(sqlite3.connect(target, timeout=30)) as new:
        old.backup(new)


def open_state() -> State:
    """The app's memory, for frontends and runs. Close it after use. Raises ConfigError if the data folder cannot be used."""
    return State(cfg.data_dir() / FILE)


class State:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path, timeout=30)  # a command may run while `watch` is writing
        self.db.row_factory = sqlite3.Row
        if self.db.execute("PRAGMA user_version").fetchone()[0] < VERSION:
            self._migrate(path)

    def _migrate(self, path: Path | str) -> None:
        """Bring the file up to date, in one step that either happens or does not. A copy of what was there is kept."""
        self.db.execute("BEGIN IMMEDIATE")  # another part of the app may be about to do the same
        with self.db:
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version < VERSION and self.db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                folder = Path(path).parent / BACKUPS
                folder.mkdir(exist_ok=True)
                copy(path, folder / f"state-v{version}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.db")
            for step in range(version, VERSION):
                for statement in MIGRATIONS[step].split(";"):
                    self.db.execute(statement)
                if step == 0 and "summary" not in {row["name"] for row in self.db.execute("PRAGMA table_info(sorted)")}:
                    self.db.execute("ALTER TABLE sorted ADD COLUMN summary TEXT DEFAULT ''")  # from before 0.5
            self.db.execute(f"PRAGMA user_version = {max(version, VERSION)}")

    def close(self) -> None:
        self.db.close()

    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def take(self, key: str) -> bool:
        """Whether this was asked for, by the control panel or a command. Asking counts once."""
        with self.db:
            return self.db.execute("DELETE FROM meta WHERE key = ?", (f"ask:{key}",)).rowcount > 0

    def ask(self, key: str) -> None:
        self.set_meta(f"ask:{key}", "1")

    def set_meta(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    def is_sorted(self, msgid: int) -> bool:
        return self.db.execute("SELECT 1 FROM sorted WHERE msgid = ?", (msgid,)).fetchone() is not None

    def record_sorted(
        self, msgid: int, sender: str, subject: str, type_: str, importance: str, summary: str = ""
    ) -> None:
        """Without a summary, one that was written earlier stays."""
        with self.db:
            self.db.execute(
                "INSERT INTO sorted VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (msgid) DO UPDATE SET sender = excluded.sender, "
                "subject = excluded.subject, type = excluded.type, importance = excluded.importance, at = excluded.at, "
                "summary = CASE excluded.summary WHEN '' THEN summary ELSE excluded.summary END",
                (msgid, sender, subject, type_, importance, time.time(), summary),
            )

    def verdict(self, msgid: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM sorted WHERE msgid = ?", (msgid,)).fetchone()

    def recent(self, limit: int) -> list[sqlite3.Row]:
        """The emails sorted last, newest first."""
        return self.db.execute("SELECT * FROM sorted ORDER BY at DESC LIMIT ?", (limit,)).fetchall()

    def count_sorted(self) -> int:
        return self.db.execute("SELECT count(*) FROM sorted").fetchone()[0]

    def record_correction(self, msgid: int, type_: str, importance: str) -> None:
        """The user changed our labels in Gmail: remember it, and stop treating it as a difference."""
        row = self.verdict(msgid)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO corrections VALUES (?, ?, ?, ?, ?, ?)",
                (msgid, row["sender"], row["subject"], type_, importance, time.time()),
            )
            self.db.execute(
                "UPDATE sorted SET type = ?, importance = ? WHERE msgid = ?", (type_, importance, msgid)
            )

    def rename(self, column: str, old: str, new: str) -> None:
        """A type or importance level got another name. What was learned under the old one still counts."""
        assert column in ("type", "importance")
        with self.db:
            for table in ("sorted", "corrections"):
                self.db.execute(f"UPDATE {table} SET {column} = ? WHERE {column} = ?", (new, old))

    def set_by_user(self, msgid: int) -> bool:
        return self.db.execute("SELECT 1 FROM corrections WHERE msgid = ?", (msgid,)).fetchone() is not None

    def corrections(self, limit: int = 1000) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM corrections ORDER BY at DESC LIMIT ?", (limit,)).fetchall()

    def is_hidden(self, msgid: int) -> bool:
        return self.db.execute("SELECT 1 FROM hidden WHERE msgid = ?", (msgid,)).fetchone() is not None

    def record_hidden(self, msgid: int) -> None:
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO hidden VALUES (?)", (msgid,))

    def hidden(self) -> list[int]:
        return [row["msgid"] for row in self.db.execute("SELECT msgid FROM hidden")]

    def forget_hidden(self, msgid: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM hidden WHERE msgid = ?", (msgid,))

    def is_paused(self) -> bool:
        return self.get_meta("paused") == "1"

    def set_paused(self, paused: bool) -> None:
        """A pause lasts until it is ended, also after a restart or an update. Ending it tries again what was refused."""
        self.set_meta("paused", "1" if paused else "")
        if not paused:
            self.set_meta("mail_refused", "")
            self.forget_ai_refusal()

    def forget_ai_refusal(self) -> None:
        """The AI may be asked again."""
        self.set_meta("ai_refused", "")
        self.set_meta("ai_again_at", "")

    def ai_again_at(self) -> float | None:
        """When an AI that refused is tried again, if its service said when the limit ends. None: at the next daily run."""
        return float(self.get_meta("ai_again_at") or 0) or None

    def record_usage(self, emails: int, input_: int, output: int) -> None:
        with self.db:
            self.db.execute("INSERT INTO usage VALUES (?, ?, ?, ?)", (time.time(), emails, input_, output))

    def usage(self, days: float) -> tuple[int, int]:
        """Emails sent to the AI and tokens used in the last days."""
        row = self.db.execute(
            "SELECT total(emails), total(input + output) FROM usage WHERE at > ?", (time.time() - days * 86400,)
        ).fetchone()
        return int(row[0]), int(row[1])

    def record_request(self) -> None:
        with self.db:
            self.db.execute("INSERT INTO requests VALUES (?)", (time.time(),))

    def requests(self) -> tuple[int, float]:
        """Unsubscribe requests in the last 24 hours, and when the latest one was."""
        row = self.db.execute("SELECT count(*), max(at) FROM requests WHERE at > ?", (time.time() - 86400,)).fetchone()
        return row[0], row[1] or 0.0

    def replace_history(self, lines: list) -> None:
        """Who wrote when in the last months, and what was opened. Only for the statistics."""
        with self.db:
            self.db.execute("DELETE FROM history")
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('history_at', ?)", (str(time.time()),))
            self.db.executemany(
                "INSERT OR REPLACE INTO history VALUES (?, ?, ?, ?, ?)",
                [(m.msgid, m.sender, m.name, m.at, m.seen) for m in lines if m.msgid and m.at],
            )

    def unopened(self) -> dict[int, sqlite3.Row]:
        """Emails seen unread and not opened since, by uid."""
        return {row["uid"]: row for row in self.db.execute("SELECT * FROM opens WHERE opened IS NULL")}

    def watched(self) -> set[int]:
        """The uids of every email whose opening is or was being timed."""
        return {row["uid"] for row in self.db.execute("SELECT uid FROM opens")}

    def record_unread(self, lines: list) -> None:
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO opens VALUES (?, ?, ?, ?, NULL, 0)",
                [(m.msgid, m.uid, m.sender, m.at) for m in lines],
            )

    def record_opened(self, msgids: list[int], at: float, timed: bool) -> None:
        """`timed` says whether the app was watching at that moment, so that the time can be trusted."""
        with self.db:
            self.db.executemany(
                "UPDATE opens SET opened = ?, timed = ? WHERE msgid = ? AND opened IS NULL", [(at, int(timed), m) for m in msgids]
            )

    def forget_unread(self, msgids: list[int]) -> None:
        with self.db:
            self.db.executemany("DELETE FROM opens WHERE msgid = ? AND opened IS NULL", [(m,) for m in msgids])

    def sender(self, address: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM senders WHERE address = ?", (address,)).fetchone()

    def senders(self, status: str) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM senders WHERE status = ? ORDER BY received DESC", (status,)
        ).fetchall()

    def forget_sender(self, address: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM senders WHERE address = ?", (address,))

    def set_sender(
        self, address: str, status: str, *, name: str = "", detail: str = "", received: int = 0, opened: int = 0
    ) -> None:
        old = self.sender(address)
        if old:
            name, received, opened = name or old["name"], received or old["received"], opened or old["opened"]
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO senders VALUES (?, ?, ?, ?, ?, ?, ?)",
                (address, name, status, detail, received, opened, time.time()),
            )

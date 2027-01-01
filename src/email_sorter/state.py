"""What the app remembers between runs, in one SQLite file."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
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
"""

# Sender statuses. The first three are final until the user changes their mind.
KEEP = "keep"
UNSUBSCRIBED = "unsubscribed"
MANUAL = "manual"  # needs a person to open a link
SUGGESTED = "suggested"
IN_USE = "in_use"
FAILED = "failed"


class State:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path, timeout=30)  # a command may run while `watch` is writing
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if "summary" not in {row["name"] for row in self.db.execute("PRAGMA table_info(sorted)")}:  # from before 0.5
            try:
                self.db.execute("ALTER TABLE sorted ADD COLUMN summary TEXT DEFAULT ''")
            except sqlite3.OperationalError as e:
                if "duplicate" not in str(e):  # another part of the app was first
                    raise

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

    def record_usage(self, emails: int, input_: int, output: int) -> None:
        with self.db:
            self.db.execute("INSERT INTO usage VALUES (?, ?, ?, ?)", (time.time(), emails, input_, output))

    def usage(self, days: float) -> tuple[int, int]:
        """Emails sent to the AI and tokens used in the last days."""
        row = self.db.execute(
            "SELECT total(emails), total(input + output) FROM usage WHERE at > ?", (time.time() - days * 86400,)
        ).fetchone()
        return int(row[0]), int(row[1])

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

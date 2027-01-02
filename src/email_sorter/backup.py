"""Taking everything the app remembers to another computer, or back again, as one zip file.

Passwords and API keys are not in it: they stay in the computer's own credential store.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

from . import config as cfg
from . import layer
from . import state as st

ABOUT = "email-sorter.json"
MEMORY = "state.db"
TEXTS = ("config.toml", "preferences.txt")
LARGEST = 500_000_000  # bytes in all files together


def stamp() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def export() -> bytes:
    folder, out = cfg.data_dir(), io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as pack:
        pack.writestr(ABOUT, json.dumps({"app": "email-sorter", "made": stamp(), "memory_version": st.VERSION}))
        if os.environ.get(cfg.SETTINGS_ENV):
            pack.writestr("config.toml", cfg.read_settings())
        for path in [folder / name for name in TEXTS] + layer.old_mail_files(folder):
            if path.exists() and path.name not in pack.namelist():
                pack.write(path, path.name)
        if (folder / MEMORY).exists():
            with tempfile.TemporaryDirectory() as temporary:
                st.copy(folder / MEMORY, Path(temporary, MEMORY))  # the app may be writing to it right now
                pack.write(Path(temporary, MEMORY), MEMORY)
    return out.getvalue()


def save_copy() -> Path:
    """Keep what is there now, before something replaces it."""
    folder = cfg.data_dir() / st.BACKUPS
    folder.mkdir(exist_ok=True)
    path = folder / f"before-import-{stamp()}.zip"
    path.write_bytes(export())
    return path


def restore(data: bytes) -> Path:
    """Replace what the app remembers with an export. What the export does not have stays as it is.

    Everything is checked before anything is changed, and a copy of what was there is kept. Sorting is paused
    afterwards, because the computer that the export came from may still be doing it.
    """
    cfg.check_writable()
    with tempfile.TemporaryDirectory() as temporary:
        new = _unpack(data, Path(temporary))
        kept, folder = save_copy(), cfg.data_dir()
        if MEMORY in new:
            st.copy(new.pop(MEMORY), folder / MEMORY)
        for name, path in new.items():
            (folder / name).write_bytes(path.read_bytes())
    with closing(st.State(folder / MEMORY)) as state:
        state.set_paused(True)
        for key in ("busy", "last_error", "ai_refused", "ai_again_at", "mail_refused"):
            state.set_meta(key, "")
    return kept


def _unpack(data: bytes, folder: Path) -> dict[str, Path]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as pack:
            names = pack.namelist()
            if ABOUT not in names:
                raise cfg.ConfigError("This file was not exported from Email Sorter")
            for name in names:
                listed = name.lower().endswith(".csv") and not any(c in name for c in '/\\:')
                if name not in (ABOUT, MEMORY, *TEXTS) and not listed:
                    raise cfg.ConfigError(f"This file holds something that does not belong in an export: {name!r}")
            if sum(one.file_size for one in pack.infolist()) > LARGEST:
                raise cfg.ConfigError("This export is too large")
            for name in names:
                (folder / name).write_bytes(pack.read(name))
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError) as e:
        raise cfg.ConfigError(f"This file could not be opened as an export: {e}") from e
    new = {name: folder / name for name in names if name != ABOUT}
    try:
        for name in TEXTS:
            if name in new:
                text = new[name].read_text(encoding="utf-8-sig")
                if name == "config.toml":
                    cfg.parse(text)
    except UnicodeDecodeError as e:
        raise cfg.ConfigError("The settings in this export cannot be read") from e
    if MEMORY in new:
        _check_memory(new[MEMORY])
    return new


def _check_memory(path: Path) -> None:
    try:
        with closing(sqlite3.connect(path)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            fine = db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            kinds = dict(db.execute("SELECT name, type FROM sqlite_master"))
    except sqlite3.DatabaseError as e:
        raise cfg.ConfigError(f"The memory in this export is damaged: {e}") from e
    if version > st.VERSION:
        raise cfg.ConfigError("This export comes from a newer version of Email Sorter. Update this one first")
    if not fine or not {"sorted", "meta"} <= kinds.keys() or not set(kinds.values()) <= {"table", "index"}:
        raise cfg.ConfigError("The memory in this export is damaged")

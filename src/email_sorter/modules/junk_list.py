"""A list of old promotions in the data folder, for the page "All-time junk mail".

It is any CSV file there with the columns in COLUMNS. The files are only read.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from ..contract import Module, OldMail

MODULE = Module(
    name="junk-list",
    kind="list",
    title="All-time junk mail",
    gets="the CSV files with old promotions in the app's data folder, which it only reads",
    goes_to="nowhere: it stays on this computer",
)
COLUMNS = {"message_id", "received", "sender", "sender_name"}


def found(folder: Path) -> list[Path]:
    """The files that hold such a list. Only their first line is read, because the panel asks often."""
    files = []
    for path in sorted(folder.glob("*.csv")):
        try:
            with _open(path) as file:
                if COLUMNS <= set(next(csv.reader(file), [])):
                    files.append(path)
        except (OSError, csv.Error):
            continue  # not ours to complain about
    return files


def _open(path: Path):
    return open(path, encoding="utf-8-sig", errors="replace", newline="")


def read(folder: Path) -> list[OldMail]:
    """Every email in the lists. Broken lines are left out."""
    mail = []
    for path in found(folder):
        with _open(path) as file:
            for row in csv.DictReader(file):
                try:
                    day = date.fromisoformat((row["received"] or "")[:10])
                except ValueError:
                    continue
                sender = (row["sender"] or "").strip().lower()
                if sender:
                    mail.append(OldMail(row["message_id"] or "", day, sender, " ".join((row["sender_name"] or "").split())))
    return mail

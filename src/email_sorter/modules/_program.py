"""Running the command line program of an AI, for the modules that need one."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from ..contract import AIError, AIRefused

TIMEOUT = 600  # seconds for one batch
SECRET = re.compile(r"PASSWORD|API_KEY|AUTH_TOKEN|OAUTH_TOKEN|ACCESS_TOKEN|SECRET", re.IGNORECASE)
NO = re.compile(
    r"\b(usage|rate|session|weekly|daily|\d+-hour) limit|limit reached|hit your [\w -]{0,30}limit|out of [\w -]{0,20}usage|too many requests|\b(401|403|429)\b"
    r"|not (signed|logged) in|(log|sign) ?in again|/login|authenticat|credit balance",
    re.IGNORECASE,
)  # fmt: skip

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
ENDS = re.compile(  # "resets 3:30pm", "resets Oct 9, 10am", "try again at Oct 9th, 2026 10:00 AM"
    r"(?:resets?|try again)(?: at| on)?:? +"
    rf"(?:(?P<month>{'|'.join(MONTHS)})[a-z]* +(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,? +(?P<year>\d{{4}}))?(?:,| at)* +)?"
    r"(?P<hour>1[0-2]|0?[1-9])(?::(?P<minute>\d\d))? ?(?P<half>[ap])\.?m\b",
    re.IGNORECASE,
)  # fmt: skip


def problem(text: str, said: str) -> AIError:
    """The error for what the program said: a refusal, which must not be tried again and again, or any other."""
    return AIRefused(text, limit_ends(said)) if NO.search(said) else AIError(text)


def limit_ends(said: str, now: float | None = None) -> float | None:
    """When the program said that the limit ends, as a Unix time. These programs give it in this computer's own time zone."""
    found = ENDS.search(re.sub(r"\s", " ", said))
    if not found:
        return None
    today = datetime.fromtimestamp(time.time() if now is None else now)
    hour = int(found["hour"]) % 12 + (12 if found["half"].lower() == "p" else 0)
    try:
        end = today.replace(hour=hour, minute=int(found["minute"] or 0), second=0, microsecond=0)
        if found["month"]:
            month = MONTHS.index(found["month"].lower()) + 1
            end = end.replace(year=int(found["year"] or today.year), month=month, day=int(found["day"]))
            if end < today and not found["year"] and month < today.month:
                end = end.replace(year=today.year + 1)  # "resets Jan 2", said in December
        elif end < today:
            end += timedelta(days=1)
        return end.timestamp()
    except (ValueError, OverflowError, OSError):
        return None  # not a real date


def find_program(name: str, *places: Path) -> str | None:
    """A program on the PATH, or where its installer puts it: a new PATH only counts after signing in again."""
    if os.environ.get("APPDATA"):
        places += (Path(os.environ["APPDATA"]) / "npm" / f"{name}.cmd",)
    return shutil.which(name) or next((str(p) for p in places if p.exists()), None)


def run(name: str, command: list[str], prompt: str, folder: str, *, own: tuple[str, ...] = ()):
    """Run in an empty folder. It gets no password or key from this app's surroundings, except the ones named in `own`.

    That also keeps a key from being billed where the user meant to use a plan.
    """
    env = {k: v for k, v in os.environ.items() if k in own or not SECRET.search(k)}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        return subprocess.run(
            command, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=folder, env=env, timeout=TIMEOUT, creationflags=flags,
        )  # fmt: skip
    except subprocess.TimeoutExpired as e:
        raise AIError(f"{name} took more than {TIMEOUT // 60} minutes to answer") from e

"""Running the command line program of an AI, for the modules that need one."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from ..contract import AIError, AIRefused

TIMEOUT = 600  # seconds for one batch
SECRET = re.compile(r"PASSWORD|API_KEY|AUTH_TOKEN|OAUTH_TOKEN|ACCESS_TOKEN|SECRET", re.IGNORECASE)
NO = re.compile(
    r"\b(usage|rate|session|weekly|daily|\d+-hour) limit|limit reached|too many requests|\b(401|403|429)\b"
    r"|not (signed|logged) in|(log|sign) ?in again|/login|authenticat|credit balance",
    re.IGNORECASE,
)  # fmt: skip


def problem(text: str, said: str) -> AIError:
    """The error for what the program said: a refusal, which must not be tried again and again, or any other."""
    return (AIRefused if NO.search(said) else AIError)(text)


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

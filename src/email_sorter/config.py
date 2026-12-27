"""Settings, file locations and the stored password."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

import keyring

SERVICE = "email-sorter"


def data_dir() -> Path:
    base = os.environ.get("EMAIL_SORTER_HOME")
    if base:
        path = Path(base)
    elif os.name == "nt":
        path = Path(os.environ["LOCALAPPDATA"]) / "email-sorter"
    else:
        path = Path.home() / ".local" / "share" / "email-sorter"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class RunConfig:
    min_hours_between_runs: float = 20
    lookback_days: int = 14
    max_emails: int = 200
    archive_noise: bool = False
    read_clears_urgent: bool = True


@dataclass
class AIConfig:
    backend: str = "auto"
    model: str = "claude-opus-5-6"
    batch_size: int = 25


@dataclass
class UnsubscribeConfig:
    mode: str = "review"
    window_days: int = 180
    active_days: int = 30
    min_emails: int = 5
    max_read_rate: float = 0.10
    max_senders_per_run: int = 25


@dataclass
class Config:
    email: str
    about_me: str = ""
    run: RunConfig = field(default_factory=RunConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    unsubscribe: UnsubscribeConfig = field(default_factory=UnsubscribeConfig)


class ConfigError(Exception):
    pass


def _section(cls, data: dict, name: str):
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"Unknown setting in [{name}]: {', '.join(sorted(unknown))}")
    return cls(**data)


def parse(text: str) -> Config:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"config.toml is not valid: {e}") from e
    if not raw.get("email"):
        raise ConfigError("config.toml needs your email address")
    config = Config(
        email=raw["email"],
        about_me=raw.get("about_me", ""),
        run=_section(RunConfig, raw.get("run", {}), "run"),
        ai=_section(AIConfig, raw.get("ai", {}), "ai"),
        unsubscribe=_section(UnsubscribeConfig, raw.get("unsubscribe", {}), "unsubscribe"),
    )
    if config.unsubscribe.mode not in ("review", "auto", "off"):
        raise ConfigError('unsubscribe.mode must be "review", "auto" or "off"')
    if config.ai.backend not in ("auto", "claude-code", "api"):
        raise ConfigError('ai.backend must be "auto", "claude-code" or "api"')
    return config


def _preferences_file() -> Path:
    return data_dir() / "preferences.txt"


def preferences() -> str:
    path = _preferences_file()
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def add_preference(text: str) -> None:
    with _preferences_file().open("a", encoding="utf-8") as file:
        file.write(" ".join(text.split()) + "\n")


def load() -> Config:
    path = data_dir() / "config.toml"
    if not path.exists():
        raise ConfigError(f"No settings yet. Run: email-sorter setup  (expected {path})")
    config = parse(path.read_text(encoding="utf-8"))
    config.about_me = f"{config.about_me}\n{preferences()}".strip()
    return config


def get_password(email: str) -> str:
    password = keyring.get_password(SERVICE, email)
    if not password:
        raise ConfigError("No Gmail app password saved. Run: email-sorter setup")
    return password


def set_password(email: str, password: str) -> None:
    keyring.set_password(SERVICE, email, password.replace(" ", ""))

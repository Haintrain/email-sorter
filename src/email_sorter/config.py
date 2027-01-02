"""Settings, file locations and the stored password."""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from urllib.parse import urlsplit

import keyring
import keyring.errors

from .contract import is_local

SERVICE = "email-sorter"
HOME_ENV = "EMAIL_SORTER_HOME"  # the folder for everything the app keeps
# For servers and containers, which have no credential store and often no easy way to edit a file.
SETTINGS_ENV = "EMAIL_SORTER_CONFIG"  # the whole text of config.toml
PASSWORD_ENV = "EMAIL_SORTER_GMAIL_PASSWORD"
KEY_ENV = "EMAIL_SORTER_API_KEY"

DAILY_HOURS = 20  # a full run this long after the last one counts as the daily run

# The defaults. [types] and [importance] in config.toml replace them.
TYPES = {
    "Personal": "written by a real person to the user",
    "Jobs": "job alerts, applications, recruiters, interviews",
    "Money": "bills, payments, bank, tax, payslips",
    "Orders": "purchases, deliveries, bookings, travel",
    "Accounts": "sign-ins, security alerts, verification, changes to an account",
    "Social": "social networks, forums, communities, games",
    "Creators": "posts and updates from content creators the user follows or supports, on Patreon or any similar "
    "site. Normally the second level of importance. Receipts and marketing from the site itself are not Creators",
    "Newsletters": "articles and digests the user subscribed to",
    "Promotions": "sales, offers, marketing",
    "Other": "none of the above",
}

IMPORTANCE = {
    "1 Act now": "needs the user to do something, or would cost them if missed: a deadline, a bill due, "
    "a person waiting for an answer, an interview, a security alert about something unexpected",
    "2 Worth reading": "useful to know, nothing to do: a confirmation, a delivery update, a reply for information",
    "3 Low": "routine or automated, fine to skim or skip",
    "4 Noise": "marketing and bulk mail the user would not miss",
}


def data_dir() -> Path:
    """The folder for everything the app keeps, made if needed. Raises ConfigError if that cannot be done."""
    base = os.environ.get(HOME_ENV)
    if base:
        path = Path(base)
    elif os.name == "nt":
        path = Path(os.environ["LOCALAPPDATA"]) / "email-sorter"
    else:
        path = Path.home() / ".local" / "share" / "email-sorter"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ConfigError(f"The data folder {path} cannot be used: {e.strerror or e}. Make it available, or set {HOME_ENV} to another folder.") from e
    return path


@dataclass
class RunConfig:
    min_hours_between_runs: float = DAILY_HOURS
    lookback_days: int = 14
    max_emails: int = 200
    archive_noise: bool = False
    hide: list[str] = field(default_factory=list)
    read_clears_urgent: bool = True


@dataclass
class WatchConfig:
    """For the app that stays running. `email-sorter run` also follows daily_tokens."""

    on_arrival: bool = True  # False sorts once a day, which uses fewer tokens
    every_minutes: float = 1
    daily_tokens: int = 100_000


@dataclass
class AIConfig:
    backend: str = "auto"
    model: str = ""
    base_url: str = ""
    batch_size: int = 25


@dataclass
class UnsubscribeConfig:
    mode: str = "review"
    window_days: int = 180
    active_days: int = 30
    min_emails: int = 5
    max_read_rate: float = 0.10
    max_senders_per_run: int = 25
    daily_limit: int = 50


@dataclass
class ModulesConfig:
    """What the user allowed, by module name. None: settings from before there were permissions."""

    allowed: list[str] | None = None


@dataclass
class Categories:
    """What an email can be. The order of importance matters: most important first, noise last."""

    types: dict[str, str] = field(default_factory=lambda: dict(TYPES))
    importance: dict[str, str] = field(default_factory=lambda: dict(IMPORTANCE))

    @property
    def urgent(self) -> str:
        return list(self.importance)[0]

    @property
    def read(self) -> str:
        """Where urgent mail goes once it has been read."""
        return list(self.importance)[1]

    @property
    def low(self) -> str:
        return list(self.importance)[-2]

    @property
    def noise(self) -> str:
        return list(self.importance)[-1]

    @property
    def labels(self) -> list[str]:
        return [f"Type/{t}" for t in self.types] + [f"Priority/{i}" for i in self.importance]


@dataclass
class Config:
    email: str
    about_me: str = ""
    run: RunConfig = field(default_factory=RunConfig)
    watch: WatchConfig = field(default_factory=WatchConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    categories: Categories = field(default_factory=Categories)
    unsubscribe: UnsubscribeConfig = field(default_factory=UnsubscribeConfig)
    modules: ModulesConfig = field(default_factory=ModulesConfig)

    @property
    def hidden(self) -> set[str]:
        """The types and importance levels whose mail is kept out of the inbox."""
        return {*self.run.hide, *([self.categories.noise] if self.run.archive_noise else [])}


class ConfigError(Exception):
    pass


def _section(cls, data: dict, name: str):
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"Unknown setting in [{name}]: {', '.join(sorted(unknown))}")
    return cls(**data)


def _names(table, section: str, least: int, most: int) -> dict[str, str]:
    """A table of names and meanings. Every name becomes a Gmail label, so it has to work as one."""
    if not isinstance(table, dict) or not least <= len(table) <= most:
        raise ConfigError(f"[{section}] needs {least} to {most} lines, each like: \"Name\" = \"what it means\"")
    seen = set()
    for name, meaning in table.items():
        if not isinstance(meaning, str):
            raise ConfigError(f"[{section}] {name!r} needs its meaning in quotes")
        if not all(part and part == part.strip() for part in name.split("/")) or re.search(r'[\x00-\x1f"\\]', name):
            raise ConfigError(f"[{section}] {name!r} cannot be used as a Gmail label")
        if name.lower() in seen:
            raise ConfigError(f"[{section}] has {name!r} twice. Gmail does not tell capitals apart")
        seen.add(name.lower())
    return table


def clean_url(url: str) -> str:
    """Accepts the address with or without the last part, as providers write it both ways."""
    url = url.strip().rstrip("/").removesuffix("/chat/completions")
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ("http", "https") and parts.hostname and not parts.query and not parts.fragment
        _ = parts.port
    except ValueError:
        valid = False
    if not valid:
        raise ConfigError("ai.base_url must be a web address, such as https://api.openai.com/v1")
    if "@" in parts.netloc:
        raise ConfigError("Do not put a key or password in ai.base_url. Save a key in the control panel, or with: email-sorter ai")
    if parts.scheme == "http" and not is_local(url):
        raise ConfigError("ai.base_url must start with https://, or your emails could be read on the way")
    return url


def _ai(data: dict) -> AIConfig:
    from . import layer  # it reads settings itself, so it cannot be imported before them

    ai = _section(AIConfig, data, "ai")
    if not isinstance(ai.backend, str) or not isinstance(ai.model, str) or not isinstance(ai.base_url, str):
        raise ConfigError("ai.backend, ai.model and ai.base_url must be in quotes")
    if ai.base_url:
        ai.base_url = clean_url(ai.base_url)
    layer.check_ai(ai)
    if type(ai.batch_size) is not int or ai.batch_size < 1:
        raise ConfigError("ai.batch_size must be 1 or more")
    return ai


def _modules(data: dict) -> ModulesConfig:
    modules = _section(ModulesConfig, data, "modules")
    names = modules.allowed
    if names is not None and not (isinstance(names, list) and all(isinstance(name, str) for name in names)):
        raise ConfigError('modules.allowed must be a list, such as ["gmail", "ollama"]')
    return modules


def _watch(data: dict) -> WatchConfig:
    watch = _section(WatchConfig, data, "watch")
    if type(watch.on_arrival) is not bool:
        raise ConfigError("watch.on_arrival must be true or false")
    if type(watch.every_minutes) not in (int, float) or not 0.5 <= watch.every_minutes <= 1440:
        raise ConfigError("watch.every_minutes must be between 0.5 and 1440")
    if type(watch.daily_tokens) is not int or watch.daily_tokens < 0:
        raise ConfigError("watch.daily_tokens must be a whole number, or 0 for no limit")
    return watch


def check_hide(names, categories: Categories) -> None:
    if not isinstance(names, list):
        raise ConfigError('run.hide must be a list, such as ["4 Noise", "Promotions"]')
    for name in names:
        if name == categories.urgent:
            raise ConfigError(f"{name!r} cannot be hidden, because it is the mail you most need to see")
        if name not in [*categories.types, *categories.importance]:
            choices = ", ".join([*categories.types, *list(categories.importance)[1:]])
            raise ConfigError(f"run.hide has {name!r}, which is not one of: {choices}")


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
        watch=_watch(raw.get("watch", {})),
        ai=_ai(raw.get("ai", {})),
        categories=Categories(
            types=_names(raw.get("types", dict(TYPES)), "types", 2, 50),
            importance=_names(raw.get("importance", dict(IMPORTANCE)), "importance", 3, 9),
        ),
        unsubscribe=_section(UnsubscribeConfig, raw.get("unsubscribe", {}), "unsubscribe"),
        modules=_modules(raw.get("modules", {})),
    )
    if config.unsubscribe.mode not in ("review", "auto", "off"):
        raise ConfigError('unsubscribe.mode must be "review", "auto" or "off"')
    if type(config.unsubscribe.daily_limit) is not int or config.unsubscribe.daily_limit < 0:
        raise ConfigError("unsubscribe.daily_limit must be a whole number")
    check_hide(config.run.hide, config.categories)
    return config


def _preferences_file() -> Path:
    return data_dir() / "preferences.txt"


def preferences() -> str:
    path = _preferences_file()
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def add_preference(text: str) -> None:
    with _preferences_file().open("a", encoding="utf-8") as file:
        file.write(" ".join(text.split()) + "\n")


def set_preferences(text: str) -> None:
    """Replace everything the user told the AI, one rule per line."""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    _preferences_file().write_text("".join(f"{line}\n" for line in lines if line), encoding="utf-8")


def settings_file() -> Path:
    return data_dir() / "config.toml"


def toml(value: str | int | list) -> str:
    """A JSON string is also a valid TOML string, as long as emoji are left as they are."""
    return json.dumps(value, ensure_ascii=False)


def _checked(lines: list[str], expected: Config, name: str) -> str:
    new = "\n".join(lines) + "\n"
    try:
        safe = parse(new) == expected
    except ConfigError:
        safe = False
    if not safe:
        raise ConfigError(f"Could not change config.toml safely. Edit its [{name}] section by hand")
    return new


def _find_section(text: str, name: str) -> tuple[list[str], int, int]:
    """The lines of the file, and where this section's header and end are. An absent section is added."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if re.match(rf"\s*\[\s*{name}\s*\]", line)), None)
    if start is None:
        lines += ["", f"[{name}]"]
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    return lines, start, end


def _with_values(text: str, name: str, values: dict, expected: Config) -> str:
    """The settings with these values in one section. Everything else in the file, comments too, stays as it was."""
    lines, start, end = _find_section(text, name)
    section = [line for line in lines[start + 1 : end] if not re.match(rf"\s*({'|'.join(values)})\s*=", line)]
    written = [f"{key} = {toml(value)}" for key, value in values.items()]
    return _checked([*lines[: start + 1], *written, *section, *lines[end:]], expected, name)


def with_top(text: str, **values: str) -> str:
    """The settings with a new email or about_me, which stand above the first section."""
    expected = parse(text)
    for key, value in values.items():
        setattr(expected, key, value)
    lines = text.splitlines()
    end = next((i for i, line in enumerate(lines) if line.lstrip().startswith("[")), len(lines))
    top = [line for line in lines[:end] if not re.match(rf"\s*({'|'.join(values)})\s*=", line)]
    return _checked([f"{k} = {toml(v)}" for k, v in values.items()] + top + lines[end:], expected, "top")


def with_options(text: str, name: str, **values) -> str:
    """The settings with some values of one section changed."""
    expected = parse(text)
    for key, value in values.items():
        setattr(getattr(expected, name), key, value)
    return _with_values(text, name, values, expected)


def with_lists(text: str, categories: Categories, hide: list[str]) -> str:
    """The settings with other types, importance levels and hidden labels. These change together, as hide names them."""
    for name, least, most in (("types", 2, 50), ("importance", 3, 9)):
        _names(getattr(categories, name), name, least, most)
    check_hide(hide, categories)
    expected = parse(text)
    expected.categories, expected.run.hide = categories, hide
    lines, start, end = _find_section(text, "run")
    section = [line for line in lines[start + 1 : end] if not re.match(r"\s*hide\s*=", line)]
    text = "\n".join([*lines[: start + 1], f"hide = {toml(hide)}", *section, *lines[end:]])
    for name in ("types", "importance"):
        lines, start, end = _find_section(text, name)
        # Comments and blank lines at the end belong to the next section.
        while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
            end -= 1
        written = [f"{toml(k)} = {toml(v)}" for k, v in getattr(categories, name).items()]
        text = "\n".join([*lines[: start + 1], *written, *lines[end:]])
    return _checked(text.splitlines(), expected, "types")


def with_ai(text: str, ai: AIConfig) -> str:
    expected = parse(text)
    expected.ai = ai
    return _with_values(text, "ai", {f.name: getattr(ai, f.name) for f in fields(ai)}, expected)


def with_hide(text: str, names: list[str]) -> str:
    expected = parse(text)
    check_hide(names, expected.categories)
    expected.run.hide = names
    return _with_values(text, "run", {"hide": names}, expected)


def with_categories(text: str) -> str:
    """The settings with the lists of types and importance written out, ready to edit."""
    raw, config = tomllib.loads(text), parse(text)
    for name, note, table in (
        ("types", "What an email can be. Change, add or remove lines.", config.categories.types),
        ("importance", "Most important first, noise last. Gmail sorts labels by name, hence the numbers.", config.categories.importance),
    ):  # fmt: skip
        if name not in raw:
            text = f"{text.rstrip()}\n\n# {note}\n[{name}]\n"
            text += "".join(f"{toml(k)} = {toml(v)}\n" for k, v in table.items())
    return text


def exists() -> bool:
    return bool(os.environ.get(SETTINGS_ENV)) or settings_file().exists()


def read_settings() -> str:
    if os.environ.get(SETTINGS_ENV):
        return os.environ[SETTINGS_ENV]
    path = settings_file()
    if not path.exists():
        raise ConfigError("Not set up yet. Open the control panel, or run: email-sorter setup")
    return path.read_text(encoding="utf-8-sig")  # some Windows editors put a mark in front


def check_writable() -> None:
    if os.environ.get(SETTINGS_ENV):
        raise ConfigError(f"The settings come from {SETTINGS_ENV}. Change them there.")


def write_settings(text: str) -> None:
    check_writable()
    settings_file().write_text(text, encoding="utf-8")


def load() -> Config:
    config = parse(read_settings())
    config.about_me = f"{config.about_me}\n{preferences()}".strip()
    return config


def get_password(email: str) -> str:
    password = os.environ.get(PASSWORD_ENV, "").replace(" ", "")
    if password:
        return password
    try:
        password = keyring.get_password(SERVICE, email)
    except keyring.errors.KeyringError:  # a server or container usually has nowhere to keep one
        password = None
    if not password:
        raise ConfigError(f"No Gmail app password saved. Connect Gmail in the control panel, or run: email-sorter setup  (on a server, set {PASSWORD_ENV})")
    return password


def set_password(email: str, password: str) -> None:
    keyring.set_password(SERVICE, email, password.replace(" ", ""))


def _key_name(url: str) -> str:
    """A key belongs to one server, so changing the address never sends it somewhere else."""
    parts = urlsplit(url)
    return f"ai:{parts.scheme}://{parts.netloc.lower()}"


def ai_key(url: str) -> str | None:
    """The saved key for this server. Local servers usually have none."""
    try:
        return os.environ.get(KEY_ENV) or keyring.get_password(SERVICE, _key_name(url))
    except keyring.errors.KeyringError:
        return None


def set_ai_key(url: str, key: str) -> None:
    keyring.set_password(SERVICE, _key_name(url), key)

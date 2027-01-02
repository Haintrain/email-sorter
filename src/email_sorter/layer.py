"""The integration layer: the only way between the app and its modules, in both directions.

It finds the modules, checks that the user allowed them, gives each one only what it needs, and checks what comes back.
A module that is broken or missing is left out, and everything that does not need it keeps working.
"""

from __future__ import annotations

import logging
import os
import pkgutil
from datetime import date
from functools import cache
from importlib import import_module
from pathlib import Path
from types import ModuleType

from . import config as cfg
from . import modules as package
from .contract import (
    KINDS, AIError, AISettings, Ask, BadReply, MailBox, MailError, Module, OldMail, RequestFailed,
)  # fmt: skip

OFF = "off"  # the choice to use no AI
AUTO = "auto"

log = logging.getLogger("email_sorter")


# --- finding them ------------------------------------------------------------------------------


@cache
def _load() -> tuple[dict[str, ModuleType], dict[str, str]]:
    """Every module by name, and what is wrong with the ones that cannot be used, by file."""
    good: dict[str, ModuleType] = {}
    broken: dict[str, str] = {}
    for found in pkgutil.iter_modules(package.__path__):
        if found.name.startswith("_"):
            continue
        try:
            code = import_module(f"{package.__name__}.{found.name}")
            about = code.MODULE
            if not isinstance(about, Module) or about.kind not in KINDS:
                raise TypeError("its MODULE does not say what it is")
            missing = [name for name in KINDS[about.kind] if not callable(getattr(code, name, None))]
            if missing:
                raise TypeError(f"it has no {' or '.join(missing)}")
            if about.name in good:
                raise TypeError(f"another module is already called {about.name}")
            good[about.name] = code
        except Exception as e:  # whatever is wrong with one file must not stop the others
            log.warning("The module %s was left out: %s", found.name, e)
            broken[found.name] = str(e) or repr(e)
    return good, broken


def modules(kind: str = "") -> dict[str, Module]:
    return {name: code.MODULE for name, code in _load()[0].items() if kind in ("", code.MODULE.kind)}


def _first(kind: str) -> ModuleType | None:
    return next((code for code in _load()[0].values() if code.MODULE.kind == kind), None)


# --- permission --------------------------------------------------------------------------------


def allowed(config: cfg.Config, name: str) -> bool:
    """Settings from before there were permissions name nothing. What they already used keeps working."""
    return config.modules.allowed is None or name in config.modules.allowed


def with_permission(text: str, name: str, yes: bool) -> str:
    """The settings with a module allowed or not. From then on, only what is named there is allowed."""
    if name not in modules():
        raise cfg.ConfigError(f"There is no module called {name!r}. There are: {', '.join(modules())}")
    config = cfg.parse(text)
    now = config.modules.allowed
    if now is None:
        now = [n for n, about in modules().items() if about.kind != "ai"] + [chosen_ai(config.ai)]
    names = {*now, name} if yes else {*now} - {name}
    return cfg.with_options(text, "modules", allowed=sorted(names - {OFF}))


def describe(config: cfg.Config) -> dict:
    """What every module gets and where that goes, for the person who decides."""
    chosen = chosen_ai(config.ai)
    rows = []
    for name, about in modules().items():
        used = about.kind != "ai" or name == chosen
        goes_to = config.ai.base_url if used and about.kind == "ai" and config.ai.base_url else about.goes_to
        rows.append(
            {"name": name, "kind": about.kind, "title": about.title, "gets": about.gets, "goes_to": goes_to,
             "allowed": allowed(config, name) and (used or config.modules.allowed is not None), "used": used}
        )  # fmt: skip
    return {"modules": rows, "broken": [{"name": name, "problem": problem} for name, problem in _load()[1].items()]}


# --- mail --------------------------------------------------------------------------------------


def mail_allowed(config: cfg.Config) -> bool:
    return any(allowed(config, name) for name in modules("mail"))


def allow_mail(text: str) -> str:
    for name in modules("mail"):
        text = with_permission(text, name, True)
    return text


def connect_mail(address: str, password: str) -> MailBox:
    code = _first("mail")
    if not code:
        raise MailError("There is no module that can reach your mail")
    box = code.connect(address, password)
    if not isinstance(box, MailBox):
        raise MailError(f"The module {code.MODULE.name} does not do everything the app needs")
    return box


def open_mail(config: cfg.Config, connect=None) -> MailBox:
    """The user's mailbox, if the app is allowed to open it. `connect` can stand in for the module."""
    if not mail_allowed(config):
        names = " or ".join(modules("mail"))
        raise cfg.ConfigError(f"The app is not allowed to open your mail. Allow it under Settings, or with: email-sorter allow {names}")
    return (connect or connect_mail)(config.email, cfg.get_password(config.email))


# --- AI ----------------------------------------------------------------------------------------


def chosen_ai(ai: cfg.AIConfig) -> str:
    """The name of the module that these settings mean. It may not exist, or be `off`."""
    if ai.backend != AUTO:
        return ai.backend
    ready = [
        (code.MODULE.auto, name)
        for name, code in _load()[0].items()
        if code.MODULE.kind == "ai" and code.MODULE.auto and (not hasattr(code, "find") or code.find())
    ]
    return min(ready)[1] if ready else OFF


def check_ai(ai: cfg.AIConfig) -> None:
    """Whether these settings are complete. An AI that is not there is no mistake here: only sorting stops without it."""
    about = modules("ai").get(ai.backend)
    if ai.base_url and about and "url" not in about.uses or ai.base_url and ai.backend in (AUTO, OFF):
        raise cfg.ConfigError(f'ai.base_url does not work with backend = "{ai.backend}"')
    for need, value in (("url", ai.base_url), ("model", ai.model)):
        if about and need in about.requires and not value:
            word = {"url": "a base_url", "model": "a model"}[need]
            raise cfg.ConfigError(f'ai.backend = "{ai.backend}" needs {word}. Choose the AI in the control panel, or with: email-sorter ai')


def ai_problem(config: cfg.Config) -> str:
    """Why mail is not being sorted by an AI, or nothing if it can be."""
    name = chosen_ai(config.ai)
    if name == OFF:
        return "Sorting by AI is switched off."
    if name not in modules("ai"):
        return f"There is no working AI module called {name!r}. Choose another AI under Settings, or with: email-sorter ai"
    if not allowed(config, name):
        return f"{modules()[name].title}: not allowed to see your mail yet. Allow it under Settings, or with: email-sorter allow {name}"
    return ""


def ai_choices() -> list[dict]:
    """Every way to choose an AI, in order."""
    choices = [
        {
            "backend": name, "url": preset.url, "title": preset.title, "about": preset.about, "order": preset.order,
            "uses": sorted(code.MODULE.uses), "requires": sorted(code.MODULE.requires), "gets": code.MODULE.gets,
            "default_model": code.MODULE.default_model, "guide": code.MODULE.guide,
            "found": bool(code.find()) if hasattr(code, "find") else None,
        }
        for name, code in _load()[0].items() if code.MODULE.kind == "ai"
        for preset in code.MODULE.presets
    ]  # fmt: skip
    return sorted(choices, key=lambda c: (c["order"], c["title"]))


def ai_server(ai: cfg.AIConfig) -> str:
    """The server that a key for this AI belongs to, or nothing if it has no key."""
    about = modules("ai").get(chosen_ai(ai))
    return (about.key_server or ai.base_url) if about and "key" in about.uses else ""


def _settings(about: Module, ai: cfg.AIConfig, key: str | None) -> AISettings:
    server = ai_server(ai)
    if server and not key:
        key = os.environ.get(about.key_env) if about.key_env else None
        key = key or cfg.ai_key(server)
    return AISettings(ai.model, ai.base_url or about.default_url, key if server else None)


def connect_ai(ai: cfg.AIConfig, key: str | None = None) -> Ask:
    """The way to ask this AI, without looking at permissions: for a trial with made-up mail. Nothing is sent yet."""
    name = chosen_ai(ai)
    code = _load()[0].get(name)
    if not code or code.MODULE.kind != "ai":
        raise AIError(f"There is no working AI module called {name!r}. Choose an AI in the control panel, or with: email-sorter ai")
    ask = _guarded(AIError, name, code.connect, _settings(code.MODULE, ai, key))

    def checked(prompt: str, schema: dict) -> str:
        reply = _guarded(AIError, name, ask, prompt, schema)
        if not isinstance(reply, str):
            raise BadReply("The AI gave an empty answer")
        return reply

    return checked


def ask_ai(config: cfg.Config) -> Ask:
    """The way to send the user's mail to the AI they chose and allowed."""
    problem = ai_problem(config)
    if problem:
        raise AIError(problem)
    return connect_ai(config.ai)


def ai_models(ai: cfg.AIConfig, key: str | None = None) -> list[str]:
    code = _load()[0].get(ai.backend)
    if not hasattr(code, "models"):
        return []
    settings = _settings(code.MODULE, ai, key)
    return _guarded(AIError, ai.backend, code.models, settings.url, settings.key)


def ai_sign_in(name: str) -> list[str]:
    """The command that opens this AI's own sign-in, or nothing if it has none or is not installed."""
    code = _load()[0].get(name)
    if not hasattr(code, "sign_in") or not code.find():
        return []
    return [code.find(), *code.sign_in()]


def _guarded(kind: type[Exception], name: str, work, *given):
    """Run a module's code. Trouble it did not explain becomes trouble that the app knows how to handle."""
    try:
        return work(*given)
    except kind:
        raise
    except Exception as e:
        log.debug("Trouble in the module %s", name, exc_info=True)
        raise kind(f"{name} failed: {e or repr(e)}") from e


# --- unsubscribing, and old mail ---------------------------------------------------------------


def unsubscriber(config: cfg.Config):
    """The way to ask a sender's website to stop, or None if that is not there or not allowed."""
    code = _first("unsubscribe")
    if not code or not allowed(config, code.MODULE.name):
        return None

    def post(url: str) -> int:
        status = _guarded(RequestFailed, code.MODULE.name, code.request, url)
        if type(status) is not int:
            raise RequestFailed(f"{code.MODULE.name} gave no answer")
        return status

    return post


def old_mail_files(folder: Path) -> list[Path]:
    """The files that the modules for old mail would read."""
    files = []
    for name in modules("list"):
        try:
            files += _load()[0][name].found(folder)
        except Exception as e:
            log.warning("The module %s failed: %s", name, e)
    return files


def old_mail(config: cfg.Config, folder: Path) -> list[OldMail]:
    """The emails in every list of old mail that is allowed. An email in two lists counts once."""
    seen, mail = set(), []
    for name in modules("list"):
        if not allowed(config, name):
            continue
        try:
            rows = _load()[0][name].read(folder)
        except Exception as e:
            log.warning("The module %s failed: %s", name, e)
            continue
        for row in rows:
            fine = isinstance(row, OldMail) and isinstance(row.day, date) and row.sender
            if not fine or row.msgid and row.msgid in seen:
                continue
            seen.add(row.msgid)
            mail.append(row)
    return mail

"""The control panel: a small web server that only this PC can reach, and the questions its pages ask.

Who may use it: a browser that was opened by this app. Opening the panel makes a ticket that works for a minute and is
swapped for a cookie. Every request must also name this server as its host, and every change must come from the panel's own
pages, so that other websites cannot use the panel through the browser.
"""

from __future__ import annotations

import hashlib
import hmac
import imaplib
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import threading
import time
from collections import OrderedDict
from contextlib import closing, contextmanager
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, quote, urlsplit

import keyring.errors

from . import ai, reader
from . import config as cfg
from . import state as st
from .ai import ClassifyError
from .classify import classify, try_ai
from .mailbox import INBOX, Mailbox, MailError, Message, parse_message
from .run import labels_to_verdict, unsorted, unsubscribe_from
from .state import State
from .stats import statistics
from .unsubscribe import ADDRESS
from .watch import over_limit

PORT = 47615
# Browsers send every name under .localhost to this PC. A name of its own keeps the cookie away from other local servers.
HOST = "email-sorter.localhost"
COOKIE = "email-sorter"
TICKET_SECONDS = 60
PAGE = 50  # emails per page of the list
LARGEST = 8_000_000  # bytes of one email to read, which covers the text and most pictures
KEEP_CONNECTED = 300  # seconds without a question before the connection to Gmail is dropped
PREVIEW = 15
MAX_BODY = 200_000

FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/charts.js": ("charts.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon.png": ("icon.png", "image/png"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
}
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
    "frame-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

log = logging.getLogger("email_sorter")


class NotFound(Exception):
    pass


# --- who may come in ---------------------------------------------------------------------------


def port() -> int:
    return int(os.environ.get("EMAIL_SORTER_PORT") or PORT)


def secret() -> bytes:
    """Shared by the running app and the command that opens the panel. Only this Windows user can read it."""
    path = cfg.data_dir() / "panel.key"
    try:
        with open(path, "x", encoding="ascii", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
            file.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    key = path.read_text("ascii").strip()
    if len(key) < 64:
        raise cfg.ConfigError(f"{path} is damaged. Delete it and open the control panel again")
    return key.encode()


def _sign(key: bytes, text: str) -> str:
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def ticket(key: bytes, now: float | None = None) -> str:
    until = int((now or time.time()) + TICKET_SECONDS)
    return f"{until}.{_sign(key, f'ticket {until}')}"


def ticket_works(key: bytes, text: str, now: float | None = None) -> bool:
    until, _, signature = text.partition(".")
    good = hmac.compare_digest(signature.encode(), _sign(key, f"ticket {until}").encode())
    return good and (now or time.time()) <= int(until)


def address() -> str:
    """Where to send the browser to get in."""
    return f"http://{HOST}:{port()}/open?ticket={ticket(secret())}"


# --- the mailbox, for the pages ----------------------------------------------------------------


class Mail:
    """One connection to Gmail for all pages, kept for a few minutes, because signing in takes a second or two."""

    def __init__(self, connect):
        self.connect, self.lock = connect, threading.RLock()
        self.box, self.login, self.used = None, None, 0.0
        self.letters: OrderedDict[int, tuple[reader.Letter, Message]] = OrderedDict()

    @contextmanager
    def open(self):
        with self.lock:
            config = cfg.load()
            login = (config.email, cfg.get_password(config.email))
            if self.box and (login != self.login or not self._alive()):
                self.drop()
            if not self.box:
                self.box, self.login = self.connect(*login), login
            try:
                yield self.box, config
                self.used = time.monotonic()
            except (imaplib.IMAP4.error, OSError):
                self.drop()
                raise

    def _alive(self) -> bool:
        idle = time.monotonic() - self.used
        if idle < 5:
            return True
        try:
            self.box.has_new_mail()
            return idle < KEEP_CONNECTED
        except (imaplib.IMAP4.error, OSError, MailError):
            return False

    def drop(self) -> None:
        box, self.box = self.box, None
        if box:
            box.__exit__(None, None, None)

    def drop_if_idle(self) -> None:
        if self.lock.acquire(blocking=False):  # this runs between requests, so it must never wait
            try:
                if self.box and time.monotonic() - self.used > KEEP_CONNECTED:
                    self.drop()
            finally:
                self.lock.release()

    def letter(self, box: Mailbox, msgid: int) -> tuple[reader.Letter, Message]:
        """An email's content, and its details as they were when it was downloaded."""
        if msgid not in self.letters:
            found = box.whole(_uid(box, msgid), LARGEST)
            if not found:
                raise NotFound("This email is no longer there.")
            self.letters[msgid] = reader.read(found[1]), parse_message(*found)
            if len(self.letters) > 10:
                self.letters.popitem(last=False)
        self.letters.move_to_end(msgid)
        return self.letters[msgid]


def _uid(box: Mailbox, msgid: int) -> int:
    uid = box.find(msgid)
    if uid is None:
        raise NotFound("This email is no longer there. It may have been deleted in Gmail.")
    return uid


def _text(data: dict, key: str, longest: int = 2000) -> str:
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > longest:
        raise cfg.ConfigError(f"{key} is missing or too long")
    return value.strip()


# --- the questions -----------------------------------------------------------------------------


class Panel:
    """Each public method answers one address: GET /api/mail is get_mail, POST /api/mail is post_mail."""

    def __init__(self, wake=lambda: None, connect=Mailbox.connect, ask=None):
        self.wake, self.ask = wake, ask
        self.mail = Mail(connect)
        self.counting = Mail(connect)  # counting takes Gmail seconds, and opening an email should not wait for it
        self.settings = threading.Lock()  # one change to the settings at a time

    def state(self):
        return closing(State(cfg.data_dir() / "state.db"))

    def nudge(self, *asks: str) -> None:
        """Ask the sorter for something, and have it look now instead of in a minute."""
        with self.state() as state:
            for ask in asks:
                state.ask(ask)
        self.wake()

    # status and control

    def get_status(self, query) -> dict:
        with self.state() as state:
            status = {
                "version": version(),
                "paused": state.get_meta("paused") == "1",
                "busy": state.get_meta("busy") or "",
                "waiting": state.get_meta("ask:sort") == "1",
                "last_run": float(state.get_meta("last_success") or 0) or None,
                "last_look": float(state.get_meta("last_look") or 0) or None,
                "problem": state.get_meta("last_error") or "",
                "suggestions": len(state.senders(st.SUGGESTED)),
                "gmail": False, "ready": False, "email": "",
            }  # fmt: skip
            try:
                config = cfg.load()
            except cfg.ConfigError as e:
                if cfg.exists():
                    status["problem"] = str(e)
                return status
            status |= {
                "email": config.email,
                "ready": True,
                "about_me": _own_words(),
                "types": list(config.categories.types),
                "importance": list(config.categories.importance),
                "hidden": sorted(config.hidden),
                "on_arrival": config.watch.on_arrival,
                "limit_reached": over_limit(state, config),
            }
            try:
                status["gmail"] = bool(cfg.get_password(config.email))
            except cfg.ConfigError:
                pass
            return status

    def post_control(self, data) -> dict:
        action = data.get("action")
        if action == "sort":
            self.nudge("sort")
        elif action in ("pause", "resume"):
            with self.state() as state:
                state.set_meta("paused", "1" if action == "pause" else "")
            self.wake()
        else:
            raise NotFound("Unknown action")
        return {}

    def get_activity(self, query) -> dict:
        with self.state() as state:
            recent = state.db.execute("SELECT * FROM sorted ORDER BY at DESC LIMIT 60").fetchall()
            day, month = state.usage(1), state.usage(30)
            answer = {
                "recent": [{**dict(row), "msgid": str(row["msgid"])} for row in recent],
                "day": {"emails": day[0], "tokens": day[1]},
                "month": {"emails": month[0], "tokens": month[1]},
            }
        answer["limit"] = cfg.load().watch.daily_tokens
        answer["log"] = _log_lines()
        return answer

    def get_stats(self, query) -> dict:
        with self.state() as state:
            return statistics(state, cfg.load())

    # reading mail

    def get_mail(self, query) -> dict:
        start = max(int(query.get("start", "0")), 0)
        with self.mail.open() as (box, config):
            uids = self._find(box, config, query)[::-1]
            shown = uids[start : start + PAGE]
            found = sorted(box.headlines(shown), key=lambda m: -m.uid)
        return {"total": len(uids), "emails": [_row(m, config) for m in found]}

    def _find(self, box: Mailbox, config: cfg.Config, query: dict, unread: bool = False) -> list[int]:
        words = "is:unread" if unread else ""
        if text := query.get("search", "").strip():
            return box.search(" ".join(text.split())[:300])
        if level := query.get("level"):
            # Hidden mail has left the inbox. For the other levels, mail the user archived is dealt with.
            return box.with_label(f"Priority/{level}", f"{'' if level in config.hidden else 'in:inbox'} {words}".strip())
        if kind := query.get("type"):
            return box.with_label(f"Type/{kind}", words)
        return box.search(f"in:inbox {words}".strip())

    def get_unread(self, query) -> dict:
        with self.counting.open() as (box, config):
            return {
                "inbox": len(self._find(box, config, {}, unread=True)),
                "levels": {
                    level: len(self._find(box, config, {"level": level}, unread=True))
                    for level in config.categories.importance
                },
            }

    def get_letter(self, query) -> dict:
        msgid = int(query["id"])
        with self.mail.open() as (box, config):
            known = msgid in self.mail.letters
            letter, message = self.mail.letter(box, msgid)
            if known:  # its labels may have changed since
                for now in box.meta([_uid(box, msgid)]):
                    message.labels, message.seen = now.labels, now.seen
        _, blocked = reader.page(letter, simple=query.get("view") != "original")
        link = f"https://mail.google.com/mail/?authuser={quote(config.email)}#all/{msgid:x}"
        return {
            **_row(message, config),
            "to": letter.to, "cc": letter.cc, "attachments": letter.attachments, "pictures": blocked,
            "designed": bool(letter.html), "gmail": link, "can_unsubscribe": bool(message.unsubscribe),
            "confirmed": message.authenticated or message.sender == config.email.lower(),
        }  # fmt: skip

    def letter_page(self, query) -> tuple[str, str]:
        """The email itself, and the policy it has to be shown with."""
        remote = query.get("pictures") == "1"
        with self.mail.open() as (box, _):
            letter, _ = self.mail.letter(box, int(query["id"]))
        return reader.page(letter, simple=query.get("view") != "original", remote=remote)[0], reader.policy(remote)

    def post_mail(self, data) -> dict:
        """Change one email: read or unread, in or out of the inbox, its type and its importance."""
        msgid = int(data["id"])
        with self.mail.open() as (box, config), self.state() as state:
            uid = _uid(box, msgid)
            if isinstance(data.get("seen"), bool):
                box.set_seen(uid, data["seen"])
                if data["seen"]:
                    state.record_opened([msgid], time.time(), timed=True)
            if isinstance(data.get("inbox"), bool):
                (box.add_labels if data["inbox"] else box.remove_labels)(uid, [INBOX])
            for key, prefix, names in (
                ("type", "Type", config.categories.types),
                ("importance", "Priority", config.categories.importance),
            ):
                if key not in data:
                    continue
                if data[key] not in list(names):
                    raise cfg.ConfigError(f"{data[key]!r} is not in your lists")
                labels = box.meta([uid])[0].labels
                old = [f"{prefix}/{n}" for n in names if f"{prefix}/{n}" in labels and n != data[key]]
                box.create_labels([f"{prefix}/{data[key]}"])
                box.add_labels(uid, [f"{prefix}/{data[key]}"])
                if old:
                    box.remove_labels(uid, old)
            message = box.headlines([uid])[0]
            verdict = labels_to_verdict(message.labels, config.categories)
            if verdict and ("type" in data or "importance" in data):
                if not state.is_sorted(msgid):
                    state.record_sorted(msgid, message.sender, message.subject, *verdict)
                state.record_correction(msgid, *verdict)
        return _row(message, config)

    def get_preview(self, query) -> dict:
        """What sorting would do to the newest emails, without changing anything."""
        with self.mail.open() as (box, config), self.state() as state:
            waiting = unsorted(box, state, config, dry_run=True)
            messages = box.messages([m.uid for m in waiting[:PREVIEW]])
        with self.state() as state:  # the AI can take a minute, and other pages may need Gmail meanwhile
            answers = [
                {**_row(message, config), "type": type_, "importance": importance}
                for message, type_, importance in classify(
                    messages, config.ai, config.categories, config.about_me, state.corrections(8), self.ask, state.record_usage
                )
            ]
        return {"waiting": len(waiting), "emails": answers}

    # unsubscribing

    def get_senders(self, query) -> dict:
        with self.state() as state:
            return {
                status: [dict(row) for row in state.senders(status)]
                for status in (st.SUGGESTED, st.MANUAL, st.FAILED, st.UNSUBSCRIBED, st.KEEP)
            }

    def post_senders(self, data) -> dict:
        sender, action = _text(data, "address").lower(), data.get("action")
        if not ADDRESS.fullmatch(sender):
            raise cfg.ConfigError("That is not an email address")
        with self.state() as state:
            if action == "unsubscribe":
                with self.mail.open() as (box, config):
                    unsubscribe_from(box, state, config, cfg.get_password(config.email), sender)
            elif action == "keep":
                state.set_sender(sender, st.KEEP, detail="you said keep")
            elif action == "done":
                state.set_sender(sender, st.UNSUBSCRIBED, detail="you did it on their page")
            else:
                raise NotFound("Unknown action")
            return dict(state.sender(sender))

    # how mail is sorted

    def get_sorting(self, query) -> dict:
        config = cfg.load()
        return {
            "types": [{"name": n, "meaning": m} for n, m in config.categories.types.items()],
            "importance": [{"name": n, "meaning": m} for n, m in config.categories.importance.items()],
            "hide": sorted(config.hidden),
            "about_me": _own_words(),
            "rules": cfg.preferences(),
        }

    def post_sorting(self, data) -> dict:
        """Save the lists. A renamed entry gets its Gmail label renamed too, so that its old mail stays with it."""
        cfg.check_writable()
        with self.settings:
            text, before = cfg.read_settings(), cfg.load()
            tables, renames = {}, []
            for key, prefix in (("types", "Type"), ("importance", "Priority")):
                rows = [(_text(r, "name", 100), _text(r, "meaning"), _text(r, "was", 100)) for r in data[key]]
                tables[key] = {name: meaning for name, meaning, _ in rows}
                if len(tables[key]) != len(rows) or "" in tables[key]:
                    raise cfg.ConfigError("Every line needs a name of its own")
                known = getattr(before.categories, key)
                renames += [(key, prefix, was, name) for name, _, was in rows if was in known and was != name]
            hide = [name for name in data["hide"] if name in {**tables["types"], **tables["importance"]}]
            new = cfg.with_lists(text, cfg.Categories(**tables), hide)
            new = cfg.with_top(new, about_me=_text(data, "about_me"))
            if before.run.archive_noise:  # the older way to hide the last level. The list above already includes it
                new = cfg.with_options(new, "run", archive_noise=False)
            if renames:
                self._rename_labels(renames)
            cfg.write_settings(new)
            cfg.set_preferences(_text(data, "rules", 20_000))
            with self.state() as state:
                for key, _, old, name in renames:
                    state.rename("type" if key == "types" else "importance", old, name)
        shown_again = before.hidden - set(hide)
        self.nudge("tidy", *(["unhide"] if shown_again else []))
        return self.get_sorting({})

    def _rename_labels(self, renames: list) -> None:
        with self.mail.open() as (box, _):
            existing, done = box.label_names(), []
            for _, prefix, old, new in renames:
                old, new = f"{prefix}/{old}", f"{prefix}/{new}"
                try:
                    if new.lower() in existing and new.lower() != old.lower():
                        raise MailError(f"Gmail already has a label called {new!r}. Pick another name, or remove that label first.")
                    if old.lower() in existing:
                        box.rename_label(old, new)
                        done.append((old, new))
                except MailError:
                    for was, now in reversed(done):
                        box.rename_label(now, was)
                    raise

    def get_options(self, query) -> dict:
        config = cfg.load()
        return {
            "on_arrival": config.watch.on_arrival,
            "daily_tokens": config.watch.daily_tokens,
            "read_clears_urgent": config.run.read_clears_urgent,
            "unsubscribe": config.unsubscribe.mode,
        }

    def post_options(self, data) -> dict:
        tokens = data.get("daily_tokens")
        if type(tokens) is not int or not 0 <= tokens <= 10**9:
            raise cfg.ConfigError("The daily limit must be a whole number, or 0 for no limit")
        if data.get("unsubscribe") not in ("review", "auto", "off"):
            raise cfg.ConfigError("Choose what to do about unsubscribing")
        with self.settings:
            text = cfg.with_options(
                cfg.read_settings(), "watch", on_arrival=data.get("on_arrival") is True, daily_tokens=tokens
            )
            text = cfg.with_options(text, "run", read_clears_urgent=data.get("read_clears_urgent") is True)
            cfg.write_settings(cfg.with_options(text, "unsubscribe", mode=data["unsubscribe"]))
        self.wake()
        return self.get_options({})

    # connecting Gmail and an AI

    def post_gmail(self, data) -> dict:
        address_, password = _text(data, "email").lower(), _text(data, "password").replace(" ", "")
        if not ADDRESS.fullmatch(address_):
            raise cfg.ConfigError("That does not look like an email address")
        if not password:
            raise cfg.ConfigError("Paste the app password")
        with self.mail.connect(address_, password):
            pass
        with self.settings:
            first = not cfg.exists()
            if first:
                text = f"email = {cfg.toml(address_)}\n"
            else:
                text = cfg.with_top(cfg.read_settings(), email=address_)
            cfg.set_password(address_, password)
            if first:
                with self.state() as state:
                    state.set_meta("paused", "1")  # nothing is sorted until the user has seen how and says start
            cfg.write_settings(text)
        self.wake()
        return {}

    def get_ai(self, query) -> dict:
        config = cfg.load().ai
        chosen = config.backend
        if chosen == "auto":
            chosen = "claude-code" if ai.find_claude() else "api"
        return {
            "backend": chosen, "model": config.model, "base_url": config.base_url,
            "has_key": bool(chosen in ("api", "endpoint") and cfg.ai_key(config.base_url or cfg.ANTHROPIC_URL)),
            "default_model": ai.CLAUDE_MODEL,
            "found": {"claude-code": bool(ai.find_claude()), "codex": bool(ai.find_codex())},
        }  # fmt: skip

    def _wanted_ai(self, data) -> tuple[cfg.AIConfig, str | None]:
        chosen = cfg.AIConfig(backend=data.get("backend"), model=_text(data, "model", 200))
        if chosen.backend not in cfg.BACKENDS:
            raise cfg.ConfigError("Choose an AI")
        if chosen.backend in ("endpoint", "ollama"):
            chosen.base_url = cfg.clean_url(_text(data, "base_url") or (ai.OLLAMA_URL if chosen.backend == "ollama" else ""))
            if cfg.is_local(chosen.base_url):
                chosen.batch_size = 5  # small models lose track of long lists
        return chosen, _text(data, "key") or None

    def post_models(self, data) -> dict:
        chosen, key = self._wanted_ai(data)
        return {"models": ai.list_models(chosen.backend, chosen.base_url, key or cfg.ai_key(chosen.base_url))}

    def post_ai(self, data) -> dict:
        """Try this AI on a made-up email, and save it only if that works."""
        cfg.check_writable()
        chosen, key = self._wanted_ai(data)
        if chosen.backend in ("endpoint", "ollama") and not chosen.model:
            raise cfg.ConfigError("Name the model to use")
        config = cfg.load()
        if chosen.base_url == config.ai.base_url and chosen.backend == config.ai.backend:
            chosen.batch_size = config.ai.batch_size  # only the model changes, so keep what the user set
        type_, importance = try_ai(chosen, config.categories, key, self.ask)
        with self.settings:
            text = cfg.with_ai(cfg.read_settings(), chosen)
            if key:
                cfg.set_ai_key(chosen.base_url or cfg.ANTHROPIC_URL, key)
            cfg.write_settings(text)
        self.wake()
        return {"type": type_, "importance": importance}

    def post_signin(self, data) -> dict:
        """Open the AI's own sign-in, which continues in the browser."""
        program, words = {
            "claude-code": (ai.find_claude(), ["auth", "login"]),
            "codex": (ai.find_codex(), ["login"]),
        }.get(data.get("backend"), (None, []))
        if not program:
            raise cfg.ConfigError("That program is not installed on this PC")
        flags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
        subprocess.Popen([program, *words], creationflags=flags)
        return {}


def version() -> str:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as installed

    try:
        return installed("email-sorter")
    except PackageNotFoundError:
        return ""


def _own_words() -> str:
    """about_me as it is in the file, without the rules that load() adds to it."""
    return cfg.parse(cfg.read_settings()).about_me


def _log_lines() -> list[str]:
    path = cfg.data_dir() / "email-sorter.log"
    if not path.exists():
        return []
    with path.open("rb") as file:
        file.seek(max(path.stat().st_size - 30_000, 0))
        return file.read().decode("utf-8", "replace").splitlines()[1:][-80:][::-1]


def _row(message, config: cfg.Config) -> dict:
    def shown(prefix: str, names) -> str:
        return next((n for n in names if f"{prefix}/{n}" in message.labels), "")

    return {
        "id": str(message.msgid),  # too large for a number in JavaScript
        "sender": message.sender,
        "name": message.name or message.sender,
        "subject": message.subject,
        "at": message.at,
        "seen": message.seen,
        "inbox": INBOX in message.labels,
        "type": shown("Type", config.categories.types),
        "importance": shown("Priority", config.categories.importance),
    }


# --- the web server ----------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *args) -> None:
        pass  # addresses can hold what the user searched for

    def version_string(self) -> str:
        return "email-sorter"

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        if not self._host_is_ours():
            return
        if parts.path in FILES:
            name, kind = FILES[parts.path]
            return self._send(HTTPStatus.OK, files("email_sorter").joinpath("web", name).read_bytes(), kind)
        if parts.path == "/hello":
            return self._json(HTTPStatus.OK, {"app": "email-sorter"})
        if parts.path == "/open":
            return self._let_in(query.get("ticket", ""))
        if not self._is_signed_in():
            return
        if parts.path == "/letter":
            return self._answer(lambda: self.server.panel.letter_page(query), page=True)
        self._call("get", parts.path, query)

    def do_POST(self) -> None:
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_BODY:
            self.close_connection = True
            return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Too long"})
        body = self.rfile.read(int(length))
        if not self._host_is_ours() or not self._is_signed_in():
            return
        # A page from another site cannot add this header without asking, and this server never agrees.
        origin = self.headers.get("Origin")
        if not self.headers.get("X-Email-Sorter") or (origin and origin != f"http://{self.headers.get('Host')}"):
            return self._json(HTTPStatus.FORBIDDEN, {"error": "This did not come from the control panel"})
        try:
            data = json.loads(body or b"{}")
            assert isinstance(data, dict)
        except (ValueError, AssertionError):
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "That could not be understood"})
        self._call("post", urlsplit(self.path).path, data)

    def _host_is_ours(self) -> bool:
        """Stops a website whose name was pointed at this PC."""
        own = self.server.server_address[1]
        if self.headers.get("Host") in (f"{HOST}:{own}", f"127.0.0.1:{own}"):
            return True
        self._json(HTTPStatus.FORBIDDEN, {"error": "Unknown address"})
        return False

    def _is_signed_in(self) -> bool:
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            cookie = None
        if cookie and hmac.compare_digest(cookie.value.encode(), _sign(self.server.key, "cookie").encode()):
            return True
        self._json(HTTPStatus.UNAUTHORIZED, {"error": "Open the control panel from the Start menu"})
        return False

    def _let_in(self, text: str) -> None:
        headers = {"Location": "/"}
        if ticket_works(self.server.key, text):
            value = _sign(self.server.key, "cookie")
            headers["Set-Cookie"] = f"{COOKIE}={value}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict"
        self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", headers)

    def _call(self, method: str, path: str, given: dict) -> None:
        name = re.fullmatch(r"/api/([a-z]+)", path)
        question = getattr(self.server.panel, f"{method}_{name.group(1)}", None) if name else None
        if not question:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "Nothing here"})
        self._answer(lambda: question(given))

    def _answer(self, question, page: bool = False) -> None:
        try:
            answer = question()
        except NotFound as e:
            return self._json(HTTPStatus.NOT_FOUND, {"error": str(e)})
        except (cfg.ConfigError, MailError, ClassifyError) as e:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        except keyring.errors.KeyringError as e:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": f"The password could not be saved on this PC: {e}"})
        except (KeyError, TypeError, ValueError):
            log.debug("Bad question", exc_info=True)
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "That could not be understood"})
        except (imaplib.IMAP4.error, OSError) as e:
            return self._json(HTTPStatus.BAD_GATEWAY, {"error": f"Could not reach Gmail: {e}"})
        except Exception:
            log.exception("The control panel ran into a problem")
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Something went wrong. The details are in the log."})
        if page:
            text, policy = answer
            return self._send(HTTPStatus.OK, text.encode("utf-8", "replace"), "text/html; charset=utf-8", policy=policy)
        self._json(HTTPStatus.OK, answer)

    def _json(self, status: HTTPStatus, data: dict) -> None:
        # Mail can hold halves of emoji, which cannot be written as UTF-8. ASCII output escapes them.
        self._send(status, json.dumps(data).encode(), "application/json")

    def _send(self, status, body: bytes, kind: str, headers: dict | None = None, policy: str = POLICY) -> None:
        self.send_response(status)
        for name, value in {
            "Content-Type": kind,
            "Content-Length": str(len(body)),
            "Content-Security-Policy": policy,
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Cache-Control": "no-store",
            **(headers or {}),
        }.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


class Server(ThreadingHTTPServer):
    """Listens on this PC only. Nothing else may use the same port, so the port also shows that the app is running."""

    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows that would let two programs share the port

    def __init__(self, panel: Panel, port_: int | None = None):
        self.panel, self.key = panel, secret()
        super().__init__(("127.0.0.1", port() if port_ is None else port_), Handler)

    def server_bind(self) -> None:
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def service_actions(self) -> None:
        self.panel.mail.drop_if_idle()
        self.panel.counting.drop_if_idle()

    def handle_error(self, request, client_address) -> None:
        log.debug("A browser went away", exc_info=True)

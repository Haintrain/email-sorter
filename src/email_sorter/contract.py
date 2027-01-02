"""The common formats that modules and the app share. Modules import this file and nothing else of the app.

A module is one file in `modules/`. It has a MODULE, which says what it is, and the functions its kind needs:

    mail          connect(address, password) -> MailBox
    ai            connect(AISettings) -> Ask            optional: find(), models(url, key), sign_in()
    unsubscribe   request(url) -> HTTP status
    list          read(folder) -> OldMail rows          found(folder) -> the files it would read

Only `layer.py` calls them. See docs/MODULES.md.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from email.message import EmailMessage
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit

KINDS = {"mail": ("connect",), "ai": ("connect",), "unsubscribe": ("request",), "list": ("found", "read")}

# What every AI module is given. One text, so that each place that asks for permission says the same.
AI_GETS = (
    "the sender, subject and first 500 characters of each new email, what you wrote about how mail is sorted, "
    "and the sender and subject of up to 30 emails whose labels you corrected"
)


@dataclass(frozen=True)
class Preset:
    """One way to choose an AI module. A module can have several, such as one for each kind of server."""

    order: int  # where it stands in the list of choices
    title: str
    about: str
    url: str = ""


@dataclass(frozen=True)
class Module:
    name: str  # used in the settings, so it stays the same for good
    kind: str
    title: str
    gets: str  # the data it would get, in the user's words
    goes_to: str  # where that data would go
    # only for an AI
    presets: tuple[Preset, ...] = ()
    uses: frozenset[str] = frozenset()  # of "url", "key" and "model": what the user can fill in
    requires: frozenset[str] = frozenset()  # of those, what it cannot do without
    default_url: str = ""
    default_model: str = ""
    key_server: str = ""  # the server its key belongs to, if that is always the same one
    key_env: str = ""  # a variable of its own that can hold the key
    guide: str = ""  # how to install the program it needs
    auto: int = 0  # above 0: may be picked when the user has not chosen, lowest first


@dataclass(frozen=True)
class AISettings:
    """All that an AI module learns about the settings. The key is its own, never another module's."""

    model: str = ""
    url: str = ""
    key: str | None = None


# --- problems ----------------------------------------------------------------------------------


class MailError(Exception):
    pass


class MailLost(MailError):
    """The connection broke. Trying again later is fine."""


class MailRefused(MailError):
    """The provider said no: a wrong password, a security check, or too many requests. Never try again by itself."""


class AIError(Exception):
    pass


class BadReply(AIError):
    """The AI answered, but not in the form asked for."""


class AIRefused(AIError):
    """The AI's service said no: not signed in, a limit reached, or too many requests.

    `until` is when the service said that its limit ends, as a Unix time, or None if it did not say.
    """

    def __init__(self, text: str, until: float | None = None):
        super().__init__(text)
        self.until = until


class RequestFailed(Exception):
    """An unsubscribe request could not be made."""


# --- mail --------------------------------------------------------------------------------------

INBOX = "\\Inbox"  # the label that stands for the inbox, whatever the provider calls it


@dataclass
class Meta:
    uid: int
    msgid: int
    labels: set[str]
    seen: bool
    at: float = field(default=0.0, kw_only=True)  # when it was received, in seconds since 1970 UTC
    thread: int = field(default=0, kw_only=True)


@dataclass
class Message(Meta):
    sender: str = ""
    name: str = ""
    subject: str = ""
    date: str = ""
    text: str = ""
    unsubscribe: str = ""
    unsubscribe_post: str = ""
    authenticated: bool = False


@dataclass
class SenderLine:
    """The little that is needed to count mail per sender."""

    uid: int
    sender: str
    name: str
    seen: bool
    can_unsubscribe: bool
    msgid: int = 0
    at: float = 0.0


@dataclass(frozen=True)
class Query:
    """What to look for. Every part that is filled in has to fit. The mail module puts it in its provider's language."""

    inbox: bool = False
    unread: bool = False
    sent: bool | None = None  # True: only mail the user sent. False: none of it
    label: str = ""
    sender: str = ""  # an address or a website
    to: str = ""
    purchase: bool = False  # looks like a receipt, an order or a booking
    newer_than: int = 0  # days
    older_than: int = 0


@runtime_checkable
class MailBox(Protocol):
    """What the app asks of a mail provider. Uids are numbers that grow with time, msgids stay the same for good."""

    def __enter__(self) -> MailBox: ...
    def __exit__(self, *exc) -> None: ...
    def search(self, query: Query) -> list[int]: ...
    def with_label(self, name: str, query: Query | None = None) -> list[int]: ...
    def read_with_label(self, name: str) -> list[int]: ...
    def find(self, msgid: int) -> int | None: ...
    def has_new_mail(self) -> bool: ...
    def meta(self, uids: list[int]) -> list[Meta]: ...
    def messages(self, uids: list[int]) -> list[Message]: ...
    def headlines(self, uids: list[int]) -> list[Message]: ...
    def sender_lines(self, uids: list[int]) -> list[SenderLine]: ...
    def web_link(self, address: str, message: Meta) -> str: ...
    def set_seen(self, uid: int, seen: bool) -> None: ...
    def label_names(self) -> set[str]: ...
    def create_labels(self, names: list[str]) -> None: ...
    def rename_label(self, old: str, new: str) -> None: ...
    def add_labels(self, uid: int, names: list[str]) -> None: ...
    def remove_labels(self, uid: int, names: list[str]) -> None: ...
    def archive(self, uids: list[int], label: str, *, undo: bool = False) -> None: ...
    def send(self, message: EmailMessage) -> None: ...


@dataclass(frozen=True)
class OldMail:
    """One email in a list of old mail, which may no longer exist."""

    msgid: str
    day: date
    sender: str
    name: str


# --- AI ----------------------------------------------------------------------------------------


class Reply(str):
    """The AI's text, with the tokens it took if the AI said so. Input includes anything read from a cache."""

    input = output = 0

    @classmethod
    def of(cls, text: str, input_: object, output: object) -> Reply:
        reply = cls(text)
        if type(input_) is int and type(output) is int:
            reply.input, reply.output = input_, output
        return reply


Ask = Callable[[str, dict], str]  # a prompt and a JSON schema in, the AI's text out


# --- small helpers that modules and the app both need ------------------------------------------

# Characters that marketing mail uses to pad its preview text.
_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", _INVISIBLE.sub("", text)).strip()


def is_local(url: str) -> bool:
    """On this PC, the home network, or a private network between containers."""
    host = urlsplit(url).hostname or ""
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback
    except ValueError:
        # A name without a dot is never a public address. Container networks use them, such as http://ollama:11434.
        return bool(host) and ("." not in host or host.endswith((".local", ".localhost", ".internal")))

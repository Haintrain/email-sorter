"""Gmail over IMAP, using Google's IMAP extensions for search, labels and message ids."""

from __future__ import annotations

import binascii
import email
import email.policy
import imaplib
import re
import time
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import parseaddr
from html.parser import HTMLParser
from urllib.parse import quote as quote_url

INBOX = "\\Inbox"
imaplib._MAXLINE = 10_000_000  # a search over a large inbox answers in one line, past the default limit of 1 MB
BODY_LIMIT = 60_000  # bytes of each message to download: enough for headers and the opening text


class MailError(Exception):
    pass


@dataclass
class Meta:
    uid: int
    msgid: int
    labels: set[str]
    seen: bool
    at: float = field(default=0.0, kw_only=True)  # when Gmail received it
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


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def encode_label(name: str) -> str:
    """IMAP's own encoding for folder names (RFC 3501, 5.1.3). Plain names come out unchanged, & becomes &-."""

    def encode(match: re.Match) -> str:
        data = binascii.b2a_base64(match.group().encode("utf-16-be"), newline=False).decode()
        return "&" + data.rstrip("=").replace("/", ",") + "-"

    return re.sub(r"[^\x20-\x7e]+", encode, name.replace("&", "&-"))


def decode_label(name: str) -> str:
    def decode(match: re.Match) -> str:
        data = match.group(1).replace(",", "/")
        try:
            return binascii.a2b_base64(data + "=" * (-len(data) % 4)).decode("utf-16-be") if data else "&"
        except ValueError:
            return match.group()

    return re.sub(r"&([^-]*)-", decode, name)


# --- parsing -----------------------------------------------------------------------------------


class _TextExtractor(HTMLParser):
    SKIP = {"style", "script", "title", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skipping:
            self.skipping -= 1

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)


# Characters that marketing mail uses to pad its preview text.
_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", _INVISIBLE.sub("", text)).strip()


def _part_text(part) -> str:
    payload = part.get_payload(decode=True) or b""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, "replace")
    except LookupError:
        return payload.decode("utf-8", "replace")


def body_text(message: EmailMessage) -> str:
    plain = html = ""
    for part in message.walk():
        kind = part.get_content_type()
        if kind == "text/plain" and not plain:
            plain = clean(_part_text(part))
        elif kind == "text/html" and not html:
            extractor = _TextExtractor()
            extractor.feed(_part_text(part))
            html = clean(" ".join(extractor.parts))
    return plain or html


def _header(message: EmailMessage, name: str) -> str:
    try:
        return clean(str(message.get(name, "")))
    except Exception:  # the standard library raises many different errors on malformed headers
        return ""


def _is_authenticated(message: EmailMessage) -> bool:
    """Gmail puts its own verdict first, above anything the sender wrote."""
    result = _header(message, "Authentication-Results").lower()
    return result.startswith("mx.google.com") and ("dkim=pass" in result or "dmarc=pass" in result)


def parse_message(meta: Meta, raw: bytes) -> Message:
    parsed = email.message_from_bytes(raw, policy=email.policy.default)
    name, address = parseaddr(_header(parsed, "From"))
    return Message(
        uid=meta.uid,
        msgid=meta.msgid,
        labels=meta.labels,
        seen=meta.seen,
        sender=address.lower(),
        name=name,
        subject=_header(parsed, "Subject"),
        date=_header(parsed, "Date"),
        text=body_text(parsed),
        unsubscribe=_header(parsed, "List-Unsubscribe"),
        unsubscribe_post=_header(parsed, "List-Unsubscribe-Post"),
        authenticated=_is_authenticated(parsed),
        at=meta.at,
        thread=meta.thread,
    )


def group_fetch(data: list) -> list[tuple[bytes, bytes]]:
    """Turn imaplib's flat FETCH reply into (attributes, literal) per message."""
    records: list[list[bytes]] = []
    for item in data:
        head, literal = (item[0], item[1]) if isinstance(item, tuple) else (item, b"")
        if head is None:
            continue
        if re.match(rb"\d+ \(", head):
            records.append([head, literal])
        elif records:
            records[-1][0] += b" " + head
            records[-1][1] += literal
    return [(head, literal) for head, literal in records]


def parse_labels(head: bytes) -> set[str]:
    start = head.find(b"X-GM-LABELS (")
    if start < 0:
        return set()
    text = head[start + len(b"X-GM-LABELS (") :].decode("ascii", "replace")
    labels = set()
    for match in re.finditer(r'"((?:[^"\\]|\\.)*)"|([^\s()"]+)|(\))', text):
        if match.group(3):
            break
        if match.group(1) is not None:
            labels.add(decode_label(re.sub(r"\\(.)", r"\1", match.group(1))))
        else:
            labels.add(decode_label(match.group(2)))
    return labels


def parse_meta(head: bytes) -> Meta:
    def number(name: bytes) -> int:
        match = re.search(rb"\b" + name + rb" (\d+)", head)
        return int(match.group(1)) if match else 0

    received = imaplib.Internaldate2tuple(head)  # in local time
    flags = re.search(rb"FLAGS \(([^)]*)\)", head)
    return Meta(
        uid=number(b"UID"),
        msgid=number(b"X-GM-MSGID"),
        labels=parse_labels(head),
        seen=bool(flags and b"\\Seen" in flags.group(1)),
        at=time.mktime(received) if received else 0.0,
        thread=number(b"X-GM-THRID"),
    )


def _chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


# --- connection --------------------------------------------------------------------------------


class Mailbox:
    """The "All Mail" folder. Reading here never marks anything as read."""

    def __init__(self, conn: imaplib.IMAP4):
        self.conn = conn

    @classmethod
    def connect(cls, address: str, password: str) -> Mailbox:
        conn = imaplib.IMAP4_SSL("imap.gmail.com", timeout=60)
        try:
            conn.login(address, password)
        except imaplib.IMAP4.error as e:
            raise MailError(
                "Gmail refused the sign-in. Make a new app password at "
                "https://myaccount.google.com/apppasswords and connect Gmail again in the control panel, "
                "or with: email-sorter setup"
            ) from e
        box = cls(conn)
        box._ok(conn.select(quote(box._all_mail())))
        return box

    def __enter__(self) -> Mailbox:
        return self

    def __exit__(self, *exc) -> None:
        try:
            self.conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    @staticmethod
    def _ok(reply):
        status, data = reply
        if status != "OK":
            raise MailError(f"Gmail answered {status}: {data!r}")
        return data

    def _all_mail(self) -> str:
        for line in self._ok(self.conn.list()):
            match = re.match(rb'\(([^)]*)\) "[^"]*" "?(.*?)"?$', line or b"")
            if match and b"\\All" in match.group(1):
                return match.group(2).decode("ascii")
        raise MailError(
            'Gmail is hiding "All Mail" from apps. In Gmail settings, under Labels, tick "Show in IMAP" for All Mail.'
        )

    def search(self, query: str) -> list[int]:
        """Message uids for a Gmail search, oldest first. Spam and trash are never included."""
        if query.isascii():
            return self._uids(self.conn.uid("SEARCH", "X-GM-RAW", quote(query)))
        self.conn.literal = query.encode()  # sent after the command, as the command itself has to be ASCII
        return self._uids(self.conn.uid("SEARCH", "CHARSET", "UTF-8", "X-GM-RAW"))

    def with_label(self, name: str, query: str = "") -> list[int]:
        """Message uids with this label, that also fit an ASCII search if there is one. Oldest first."""
        more = ("X-GM-RAW", quote(query)) if query else ()
        return self._uids(self.conn.uid("SEARCH", "X-GM-LABELS", quote(encode_label(name)), *more))

    def _uids(self, reply) -> list[int]:
        return [int(uid) for uid in (self._ok(reply)[0] or b"").split()]

    def has_new_mail(self) -> bool:
        """Whether mail arrived since the last time this was asked. True the first time."""
        self._ok(self.conn.noop())  # the answer carries Gmail's news, and shows that the connection still works
        return self.conn.response("EXISTS")[1] != [None]

    def find(self, msgid: int) -> int | None:
        """The uid for Gmail's own message id, or None if the email is gone."""
        data = self._ok(self.conn.uid("SEARCH", "X-GM-MSGID", str(msgid)))
        return next((int(uid) for uid in (data[0] or b"").split()), None)

    def read_with_label(self, name: str) -> list[int]:
        data = self._ok(self.conn.uid("SEARCH", "SEEN", "X-GM-LABELS", quote(encode_label(name))))
        return [int(uid) for uid in (data[0] or b"").split()]

    def _fetch(self, uids: list[int], items: str, chunk: int) -> list[tuple[bytes, bytes]]:
        records = []
        for part in _chunks(uids, chunk):
            records += group_fetch(self._ok(self.conn.uid("FETCH", ",".join(map(str, part)), f"({items})")))
        return records

    def meta(self, uids: list[int]) -> list[Meta]:
        return [parse_meta(head) for head, _ in self._fetch(uids, "UID X-GM-MSGID X-GM-LABELS FLAGS", 500)]

    def messages(self, uids: list[int]) -> list[Message]:
        items = f"UID X-GM-MSGID X-GM-LABELS FLAGS BODY.PEEK[]<0.{BODY_LIMIT}>"
        return [parse_message(parse_meta(head), raw) for head, raw in self._fetch(uids, items, 25)]

    def headlines(self, uids: list[int]) -> list[Message]:
        """What a list of emails shows: who, what and when, without downloading the emails."""
        items = "UID X-GM-MSGID X-GM-THRID X-GM-LABELS FLAGS INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)]"
        return [parse_message(parse_meta(head), raw) for head, raw in self._fetch(uids, items, 200)]

    @staticmethod
    def web_link(address: str, message: Meta) -> str:
        """Where this email opens in the provider's own website."""
        return f"https://mail.google.com/mail/?authuser={quote_url(address)}#all/{message.thread:x}"

    def set_seen(self, uid: int, seen: bool) -> None:
        self._ok(self.conn.uid("STORE", str(uid), "+FLAGS" if seen else "-FLAGS", "(\\Seen)"))

    def label_names(self) -> set[str]:
        """Every label the user has, in lower case, because Gmail does not tell capitals apart."""
        lines = [re.match(rb'\([^)]*\) "[^"]*" "?(.*?)"?$', line or b"") for line in self._ok(self.conn.list())]
        return {decode_label(m.group(1).decode("ascii", "replace").replace('\\"', '"')).lower() for m in lines if m}

    def rename_label(self, old: str, new: str) -> None:
        status, data = self.conn.rename(quote(encode_label(old)), quote(encode_label(new)))
        if status != "OK":
            raise MailError(f"Gmail could not rename the label {old!r} to {new!r}: {data!r}")

    def sender_lines(self, uids: list[int]) -> list[SenderLine]:
        items = "UID X-GM-MSGID INTERNALDATE FLAGS BODY.PEEK[HEADER.FIELDS (FROM LIST-UNSUBSCRIBE)]"
        lines = []
        for head, raw in self._fetch(uids, items, 500):
            meta = parse_meta(head)
            parsed = email.message_from_bytes(raw, policy=email.policy.default)
            name, address = parseaddr(_header(parsed, "From"))
            lines.append(
                SenderLine(
                    meta.uid, address.lower(), name, meta.seen, bool(_header(parsed, "List-Unsubscribe")),
                    meta.msgid, meta.at,
                )  # fmt: skip
            )
        return lines

    def create_labels(self, names: list[str]) -> None:
        for name in names:
            status, data = self.conn.create(quote(encode_label(name)))
            if status != "OK" and b"exists" not in (data[0] or b"").lower():
                raise MailError(f"Could not create the label {name!r}: {data!r}")

    def add_labels(self, uid: int, names: list[str]) -> None:
        self._ok(self.conn.uid("STORE", str(uid), "+X-GM-LABELS", f"({self._listed(names)})"))

    def archive(self, uids: list[int], label: str, *, undo: bool = False) -> None:
        """Move emails out of the inbox and mark them with a label, or the reverse."""
        in_, out = ("-", "+") if undo else ("+", "-")
        # Whichever step comes second is what the search looks at, so an interrupted run can simply be repeated.
        steps = [(in_, f"({quote(encode_label(label))})"), (out, f"({INBOX})")]
        ids = ",".join(map(str, uids))
        for sign, labels in reversed(steps) if undo else steps:
            self._ok(self.conn.uid("STORE", ids, f"{sign}X-GM-LABELS.SILENT", labels))

    def remove_labels(self, uid: int, names: list[str]) -> None:
        self._ok(self.conn.uid("STORE", str(uid), "-X-GM-LABELS", f"({self._listed(names)})"))

    @staticmethod
    def _listed(names: list[str]) -> str:
        """System labels such as \\Inbox are written bare, user labels are quoted."""
        return " ".join(n if n.startswith("\\") else quote(encode_label(n)) for n in names)

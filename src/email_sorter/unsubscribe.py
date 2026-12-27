"""Find senders the user never reads, and unsubscribe from them the way mail apps do."""

from __future__ import annotations

import http.client
import ipaddress
import re
import smtplib
import socket
from collections import defaultdict
from dataclasses import dataclass
from email.message import EmailMessage
from urllib.parse import parse_qs, unquote, urlsplit

from .config import UnsubscribeConfig
from .mailbox import Mailbox, Message, SenderLine

ADDRESS = re.compile(r"[a-z0-9._%+=\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)+")
SECOND_LEVEL = {"com", "co", "net", "org", "edu", "gov", "ac"}
PERSONAL_DOMAINS = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com", "proton.me",
}  # fmt: skip
PURCHASE = '{subject:receipt subject:invoice subject:"order confirmation" subject:"your order" subject:booking subject:payment}'


@dataclass
class SenderStats:
    address: str
    name: str
    received: int
    opened: int
    latest_uid: int


@dataclass
class Result:
    status: str  # "done", "manual" or "failed"
    detail: str


def organisation(address: str) -> str:
    """news@mail.shop.com.au -> shop.com.au. Good enough for searching, not a public suffix list."""
    labels = address.rsplit("@", 1)[-1].split(".")
    keep = 3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


def count_senders(lines: list[SenderLine]) -> list[SenderStats]:
    grouped: dict[str, list[SenderLine]] = defaultdict(list)
    for line in lines:
        if line.can_unsubscribe and ADDRESS.fullmatch(line.sender):
            grouped[line.sender].append(line)
    stats = []
    for address, mails in grouped.items():
        latest = max(mails, key=lambda m: m.uid)
        stats.append(SenderStats(address, latest.name, len(mails), sum(m.seen for m in mails), latest.uid))
    return sorted(stats, key=lambda s: -s.received)


def is_unread_sender(stats: SenderStats, config: UnsubscribeConfig) -> bool:
    return (
        stats.received >= config.min_emails
        and stats.opened / stats.received <= config.max_read_rate
        and organisation(stats.address) not in PERSONAL_DOMAINS
    )


def evidence_of_use(box: Mailbox, address: str) -> str | None:
    """A reason to believe the user does use this service, even if they never open its mail."""
    org = organisation(address)
    if box.search(f"in:sent to:{org}"):
        return f"you have written to {org}"
    if box.search(f"from:{org} {PURCHASE} newer_than:365d"):
        return f"{org} sent a receipt, order or booking in the last year"
    return None


# --- unsubscribing -----------------------------------------------------------------------------


def parse_header(value: str) -> tuple[str | None, str | None]:
    """The first https and the first mailto target of a List-Unsubscribe header."""
    targets = [re.sub(r"\s+", "", t) for t in re.findall(r"<([^>]+)>", value)]
    web = next((t for t in targets if t.lower().startswith("https://")), None)
    mail = next((t for t in targets if t.lower().startswith("mailto:")), None)
    return web, mail


def _public_address(host: str, port: int) -> str:
    """Resolve once and refuse anything on this PC or the home network."""
    address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][4][0]
    if not ipaddress.ip_address(address).is_global:
        raise ValueError(f"{host} is not a public address")
    return address


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects to the address that was checked, while still verifying the host's certificate."""

    def __init__(self, host: str, port: int, address: str):
        super().__init__(host, port, timeout=30)
        self.address = address

    def connect(self) -> None:
        raw = socket.create_connection((self.address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def one_click(url: str) -> int:
    """RFC 8058: one POST, no cookies, redirects not followed. Returns the HTTP status."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("not an https link")
    port = parts.port or 443
    conn = _PinnedHTTPSConnection(parts.hostname, port, _public_address(parts.hostname, port))
    try:
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        conn.request(
            "POST",
            path,
            body="List-Unsubscribe=One-Click",
            headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "email-sorter"},
        )
        return conn.getresponse().status
    finally:
        conn.close()


def unsubscribe_mail(target: str, own_address: str) -> EmailMessage:
    parts = urlsplit(target)
    to = unquote(parts.path)
    if not ADDRESS.fullmatch(to.lower()):
        raise ValueError(f"not a single email address: {to!r}")
    query = {k.lower(): v[0] for k, v in parse_qs(parts.query).items()}
    message = EmailMessage()
    message["From"], message["To"] = own_address, to
    message["Subject"] = query.get("subject", "unsubscribe")
    message.set_content(query.get("body", "unsubscribe"))
    return message


def send_mail(message: EmailMessage, own_address: str, password: str) -> None:
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as smtp:
        smtp.login(own_address, password)
        smtp.send_message(message)


def unsubscribe(message: Message, own_address: str, password: str, *, post=one_click, send=send_mail) -> Result:
    if not message.authenticated:
        return Result("failed", "Gmail could not confirm who sent this, so answering could invite more spam")
    web, mail = parse_header(message.unsubscribe)
    problem = ""
    if web and message.unsubscribe_post.lower() == "list-unsubscribe=one-click":
        try:
            status = post(web)
            if 200 <= status < 300:
                return Result("done", "one-click unsubscribe")
            problem = f"their site answered {status}"
        except (OSError, ValueError, http.client.HTTPException) as e:
            problem = str(e)
    if mail:
        try:
            send(unsubscribe_mail(mail, own_address), own_address, password)
            return Result("done", "sent an unsubscribe email")
        except (OSError, ValueError, smtplib.SMTPException) as e:
            problem = str(e)
    if web:
        return Result("manual", web)
    return Result("failed", problem or "the email has no unsubscribe link that apps can use")

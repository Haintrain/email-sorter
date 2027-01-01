"""Find senders the user never reads, and unsubscribe from them the way mail apps do."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from urllib.parse import parse_qs, unquote, urlsplit

from .config import UnsubscribeConfig
from .contract import MailBox, MailError, MailRefused, Message, Query, RequestFailed, SenderLine

ADDRESS = re.compile(r"[a-z0-9._%+=\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)+")
SECOND_LEVEL = {"com", "co", "net", "org", "edu", "gov", "ac"}
PERSONAL_DOMAINS = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com", "proton.me",
}  # fmt: skip
REFUSALS = (401, 403, 429)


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
    stop: bool = False  # the mail provider refused, so nobody else should be written to either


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


def evidence_of_use(box: MailBox, address: str) -> str | None:
    """A reason to believe the user does use this service, even if they never open its mail."""
    org = organisation(address)
    if box.search(Query(sent=True, to=org)):
        return f"you have written to {org}"
    if box.search(Query(sender=org, purchase=True, newer_than=365)):
        return f"{org} sent a receipt, order or booking in the last year"
    return None


# --- unsubscribing -----------------------------------------------------------------------------


def parse_header(value: str) -> tuple[str | None, str | None]:
    """The first https and the first mailto target of a List-Unsubscribe header."""
    targets = [re.sub(r"\s+", "", t) for t in re.findall(r"<([^>]+)>", value)]
    web = next((t for t in targets if t.lower().startswith("https://")), None)
    mail = next((t for t in targets if t.lower().startswith("mailto:")), None)
    return web, mail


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


def unsubscribe(message: Message, own_address: str, *, post: Callable[[str], int] | None, send) -> Result:
    """Ask the sender's website if `post` is given, or else send the email that their mail asks for."""
    if not message.authenticated:
        return Result("failed", "The mail provider could not confirm who sent this, so answering could invite more spam")
    web, mail = parse_header(message.unsubscribe)
    problem = ""
    if post and web and message.unsubscribe_post.lower() == "list-unsubscribe=one-click":
        try:
            status = post(web)
            if 200 <= status < 300:
                return Result("done", "one-click unsubscribe")
            if status in REFUSALS:  # they said no, so the app does not look for a way around it
                return Result("manual", web)
            problem = f"their site answered {status}"
        except RequestFailed as e:
            problem = str(e)
    if mail:
        try:
            send(unsubscribe_mail(mail, own_address))
            return Result("done", "sent an unsubscribe email")
        except MailRefused as e:
            return Result("failed", str(e), stop=True)
        except (ValueError, MailError) as e:
            problem = str(e)
    if web:
        return Result("manual", web)
    return Result("failed", problem or "the email has no unsubscribe link that apps can use")

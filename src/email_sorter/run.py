"""The steps of a daily run: learn from corrections, sort new mail, handle unsubscribes."""

from __future__ import annotations

import logging
import time
from collections import Counter

from . import state as st
from .classify import classify
from .config import Categories, Config
from .mailbox import INBOX, Mailbox, Meta, SenderLine
from .state import State
from .unsubscribe import count_senders, evidence_of_use, is_unread_sender, unsubscribe

log = logging.getLogger("email_sorter")

SUGGESTED = "Unsubscribe/1 Suggested"
DO_IT = "Unsubscribe/2 Do it"
NEVER = "Unsubscribe/3 Never"

ARCHIVED = "Archived by Email Sorter"

MAX_SCAN = 5000  # newest emails to count senders in
ARCHIVE_BATCH = 500
RECENT = 20  # how many of a sender's emails to look through for an unsubscribe header
OPENS_DAYS = 14  # how long to wait for an email to be opened
LONGEST_GAP = 300  # seconds between looks for the time of opening to count
RECHECK_DAYS = 30  # look again at a sender that was in use

EXAMPLES = 30  # how many of the latest corrections to show the AI
FEW = 5  # up to this many emails, the corrections would cost more than the emails, so
FEW_EXAMPLES = 8  # only this many are shown


def is_due(state: State, hours: float, now: float | None = None) -> bool:
    last = state.get_meta("last_success")
    return last is None or (now or time.time()) - float(last) >= hours * 3600


def labels_to_verdict(labels: set[str], categories: Categories) -> tuple[str, str] | None:
    """The type and importance shown in Gmail, if there is exactly one of each."""
    types = [t for t in categories.types if f"Type/{t}" in labels]
    levels = [i for i in categories.importance if f"Priority/{i}" in labels]
    return (types[0], levels[0]) if len(types) == len(levels) == 1 else None


def learn(metas: list[Meta], state: State, categories: Categories) -> int:
    learned = 0
    for meta in metas:
        row = state.verdict(meta.msgid)
        shown = labels_to_verdict(meta.labels, categories)
        if row and shown and shown != (row["type"], row["importance"]):
            if row["type"] in categories.types and row["importance"] in categories.importance:
                state.record_correction(meta.msgid, *shown)
                learned += 1
            else:  # the old name is gone from the settings, so this is a renamed label, not a correction
                state.record_sorted(meta.msgid, row["sender"], row["subject"], *shown)
    return learned


def clear_read_urgent(box: Mailbox, state: State, categories: Categories) -> int:
    """Move urgent mail that has been read down a level, unless the user marked it urgent themselves."""
    cleared = 0
    for meta in box.meta(box.read_with_label(f"Priority/{categories.urgent}")):
        row = state.verdict(meta.msgid)
        if not row or row["importance"] != categories.urgent or state.set_by_user(meta.msgid):
            continue
        box.add_labels(meta.uid, [f"Priority/{categories.read}"])
        box.remove_labels(meta.uid, [f"Priority/{categories.urgent}"])
        state.record_sorted(meta.msgid, row["sender"], row["subject"], row["type"], categories.read)
        cleared += 1
    return cleared


def should_hide(labels: set[str], config: Config) -> bool:
    shown = labels_to_verdict(labels, config.categories)
    return bool(shown) and shown[1] != config.categories.urgent and not config.hidden.isdisjoint(shown)


def hide(box: Mailbox, state: State, meta: Meta) -> None:
    """Take an email out of the inbox, once. If the user moves it back, it stays there."""
    box.remove_labels(meta.uid, [INBOX])
    state.record_hidden(meta.msgid)


def unhide(box: Mailbox, state: State, still: Config | None = None) -> int:
    """Put everything that was hidden back in the inbox, except what these settings still hide."""
    back = 0
    for msgid in state.hidden():
        row = state.verdict(msgid) if still else None
        if row and should_hide({f"Type/{row['type']}", f"Priority/{row['importance']}"}, still):
            continue
        uid = box.find(msgid)
        if uid is not None:
            box.add_labels(uid, [INBOX])
            back += 1
        state.forget_hidden(msgid)
    return back


def tidy(box: Mailbox, state: State, config: Config) -> None:
    """The part of a run that needs no AI, so it can happen at every start of the scheduled task."""
    metas = box.meta(box.search(f"newer_than:{config.run.lookback_days}d"))
    learned = learn(metas, state, config.categories)
    if learned:
        log.info("Learned from %d label changes you made", learned)
    if config.run.read_clears_urgent:
        cleared = clear_read_urgent(box, state, config.categories)
        if cleared:
            log.info("%d emails you have read are no longer %r", cleared, config.categories.urgent)
    hiding = [m for m in metas if INBOX in m.labels and should_hide(m.labels, config) and not state.is_hidden(m.msgid)]
    for meta in hiding:
        hide(box, state, meta)
    if hiding:
        log.info("%d emails moved out of the inbox, as set by hide", len(hiding))


def unsorted(box: Mailbox, state: State, config: Config, *, dry_run: bool = False) -> list[Meta]:
    """Inbox mail the AI has not seen, newest first.

    Mail that already has a type and an importance is left as it is and only remembered: the user labelled it, or the
    app did before it moved to another computer.
    """
    metas = box.meta(box.search(f"in:inbox newer_than:{config.run.lookback_days}d"))
    new = [m for m in metas if INBOX in m.labels and not state.is_sorted(m.msgid)]
    labelled = {m.msgid for m in new if labels_to_verdict(m.labels, config.categories)}
    if labelled and not dry_run:
        for message in box.messages([m.uid for m in new if m.msgid in labelled]):
            verdict = labels_to_verdict(message.labels, config.categories)
            if verdict:
                state.record_sorted(message.msgid, message.sender, message.subject, *verdict)
    return sorted((m for m in new if m.msgid not in labelled), key=lambda m: -m.uid)


def sort_mail(box: Mailbox, state: State, config: Config, *, dry_run: bool = False, ask=None) -> Counter:
    new = unsorted(box, state, config, dry_run=dry_run)
    chosen = new[: config.run.max_emails]
    log.info("%d new emails, sorting %d", len(new), len(chosen))
    return sort_these(box, state, config, chosen, dry_run=dry_run, ask=ask)


def sort_these(
    box: Mailbox, state: State, config: Config, metas: list[Meta], *, dry_run: bool = False, ask=None
) -> Counter:
    messages = box.messages([m.uid for m in metas])
    categories = config.categories
    fixes = [c for c in state.corrections() if c["type"] in categories.types and c["importance"] in categories.importance]
    if len(messages) <= FEW:
        senders = {m.sender for m in messages}
        fixes = sorted(fixes, key=lambda c: c["sender"] not in senders)[:FEW_EXAMPLES]  # the same senders first
    counts: Counter = Counter()
    for message, type_, importance, summary in classify(
        messages, config.ai, categories, config.about_me, fixes[:EXAMPLES], ask, state.record_usage
    ):
        if importance == categories.urgent and message.seen and config.run.read_clears_urgent:
            importance = categories.read
        counts[importance] += 1
        if dry_run:
            log.info("%-15s %-11s %s | %s", importance, type_, message.sender, message.subject)
            continue
        labels = [f"Type/{type_}", f"Priority/{importance}"]
        box.add_labels(message.uid, labels)
        state.record_sorted(message.msgid, message.sender, message.subject, type_, importance, summary)
        if should_hide(set(labels), config):
            hide(box, state, message)
    return counts


def archive_old(box: Mailbox, days: int, *, dry_run: bool = False, undo: bool = False) -> int:
    """Move inbox mail older than this many days to All Mail, or put back everything archived this way."""
    uids = box.search(f'label:"{ARCHIVED}"' if undo else f"in:inbox older_than:{days}d")
    if dry_run or not uids:
        return len(uids)
    box.create_labels([ARCHIVED])
    for start in range(0, len(uids), ARCHIVE_BATCH):
        box.archive(uids[start : start + ARCHIVE_BATCH], ARCHIVED, undo=undo)
        log.info("%d of %d", min(start + ARCHIVE_BATCH, len(uids)), len(uids))
    return len(uids)


def unsubscribe_from(box: Mailbox, state: State, config: Config, password: str, address: str) -> str:
    """Unsubscribe using the sender's newest email that offers it. Returns the sender's new status."""
    recent = [m for m in box.messages(box.search(f"from:{address}")[-RECENT:]) if m.sender == address]
    # Account notices often come from the same address without an unsubscribe header.
    message = max(recent, key=lambda m: (bool(m.unsubscribe), m.uid), default=None)
    if message is None:
        state.set_sender(address, st.FAILED, detail="none of their emails could be found")
        return st.FAILED
    result = unsubscribe(message, config.email, password)
    status = {"done": st.UNSUBSCRIBED, "manual": st.MANUAL, "failed": st.FAILED}[result.status]
    state.set_sender(address, status, name=message.name, detail=result.detail)
    log.info("%s: %s (%s)", address, status, result.detail)
    return status


def apply_choices(box: Mailbox, state: State, config: Config, password: str) -> None:
    """Act on the labels the user put on emails in Gmail."""
    for label, wanted in ((NEVER, st.KEEP), (DO_IT, st.UNSUBSCRIBED)):
        handled = {config.email.lower()}  # labelling a conversation also labels your own replies
        for message in box.messages(box.search(f'label:"{label}"')):
            if message.sender in handled:
                pass
            elif wanted == st.KEEP:
                state.set_sender(message.sender, st.KEEP, name=message.name, detail="you said never")
            else:
                known = state.sender(message.sender)
                if not known or known["status"] != st.UNSUBSCRIBED:
                    unsubscribe_from(box, state, config, password, message.sender)
            handled.add(message.sender)
            box.remove_labels(message.uid, [label, SUGGESTED])


def _settled(state: State, address: str) -> bool:
    row = state.sender(address)
    if row is None:
        return False
    if row["status"] == st.IN_USE:
        return time.time() - row["at"] < RECHECK_DAYS * 86400
    return True


def _tidy_suggestions(box: Mailbox, state: State, active: set[str]) -> None:
    """Withdraw suggestions for senders that stopped writing, and clear the label once a sender is dealt with."""
    suggested = {row["address"] for row in state.senders(st.SUGGESTED)}
    quiet = suggested - active
    for address in quiet:
        state.forget_sender(address)  # they count as new if they start again
    if quiet:
        log.info("%d suggested senders have stopped writing, suggestion withdrawn", len(quiet))
    for message in box.messages(box.search(f'label:"{SUGGESTED}"')):
        if message.sender not in suggested & active:
            box.remove_labels(message.uid, [SUGGESTED])


def scan(box: Mailbox, state: State, days: int) -> list[SenderLine]:
    """Who wrote lately and what was opened. The statistics are made from the same list."""
    lines = box.sender_lines(box.search(f"newer_than:{days}d -in:sent")[-MAX_SCAN:])
    state.replace_history(lines)
    return lines


def watch_opens(box: Mailbox, state: State, now: float, gap: float) -> None:
    """Notice which emails were opened since the last look. Gmail does not say when, so this is the only way to know.

    `gap` is how long ago the last look was. After a long one, an opened email counts as opened but not when.
    """
    unread = set(box.search(f"is:unread newer_than:{OPENS_DAYS}d -in:sent"))
    if not state.get_meta("opens_since"):
        state.set_meta("opens_since", str(now))
    known = state.unopened()
    state.record_unread(box.sender_lines(sorted(unread - state.watched())))
    gone = box.meta(sorted(known.keys() - unread))
    state.record_opened([m.msgid for m in gone if m.seen], now, gap <= LONGEST_GAP)
    opened = {m.msgid for m in gone if m.seen}
    # Deleted unopened, or too old by now. Either way there is nothing left to time.
    state.forget_unread([known[uid]["msgid"] for uid in known.keys() - unread if known[uid]["msgid"] not in opened])


def find_unused(box: Mailbox, state: State, config: Config, password: str) -> int:
    settings = config.unsubscribe
    stats = count_senders(scan(box, state, settings.window_days))
    recent = set(box.search(f"newer_than:{settings.active_days}d -in:sent"))
    active = [s for s in stats if s.latest_uid in recent]
    _tidy_suggestions(box, state, {s.address for s in active})
    unread = [s for s in active if is_unread_sender(s, settings) and not _settled(state, s.address)]
    found = 0
    for sender in unread[: settings.max_senders_per_run]:
        used = evidence_of_use(box, sender.address)
        details = dict(name=sender.name, received=sender.received, opened=sender.opened)
        if used:
            state.set_sender(sender.address, st.IN_USE, detail=used, **details)
            continue
        found += 1
        state.set_sender(sender.address, st.SUGGESTED, detail="never opened, no sign you use it", **details)
        if settings.mode == "auto":
            unsubscribe_from(box, state, config, password, sender.address)
        else:
            box.add_labels(sender.latest_uid, [SUGGESTED])
    return found


def run(box: Mailbox, state: State, config: Config, password: str, *, dry_run: bool = False, ask=None) -> None:
    if dry_run:
        sort_mail(box, state, config, dry_run=True, ask=ask)
        return
    box.create_labels([*config.categories.labels, SUGGESTED, DO_IT, NEVER])
    if config.unsubscribe.mode != "off":
        apply_choices(box, state, config, password)
    tidy(box, state, config)
    counts = sort_mail(box, state, config, ask=ask)
    log.info("Sorted: %s", ", ".join(f"{n} {level}" for level, n in sorted(counts.items())) or "nothing new")
    if config.unsubscribe.mode != "off":
        log.info("%d unused senders found", find_unused(box, state, config, password))
    else:
        scan(box, state, config.unsubscribe.window_days)
    state.set_meta("last_success", str(time.time()))

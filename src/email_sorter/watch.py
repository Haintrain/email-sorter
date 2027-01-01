"""Stay connected to Gmail and sort mail as it arrives. Also does the daily run, so nothing else has to be scheduled."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager

from . import config as cfg
from .config import Config
from .mailbox import Mailbox
from .run import is_due, run, scan, sort_these, tidy, unhide, unsorted, watch_opens
from .state import State

TIDY_EVERY = 15 * 60  # seconds between checks for label changes and read mail, which use no AI
LONGEST_PAUSE = 3600  # seconds between tries while something is wrong

log = logging.getLogger("email_sorter")


def over_limit(state: State, config: Config) -> bool:
    return bool(config.watch.daily_tokens) and state.usage(1)[1] >= config.watch.daily_tokens


def sort_arrivals(box: Mailbox, state: State, config: Config, tried: set[int], ask=None) -> bool:
    """Sort one batch of new mail. Returns whether more is waiting.

    `tried` keeps an email the AI cannot sort from being paid for again and again: the daily run retries it.
    """
    waiting = [m for m in unsorted(box, state, config) if m.msgid not in tried]
    if not waiting:
        return False
    if over_limit(state, config):
        log.info("Daily token limit reached, so %d new emails wait for the daily run", len(waiting))
        return False
    batch = waiting[: config.ai.batch_size]
    counts = sort_these(box, state, config, batch, ask=ask)
    tried.update(m.msgid for m in batch)
    log.info("Sorted on arrival: %s", ", ".join(f"{n} {level}" for level, n in sorted(counts.items())) or "none")
    return len(waiting) > len(batch)


@contextmanager
def busy(state: State, what: str):
    """Shown in the control panel while it lasts."""
    state.set_meta("busy", what)
    try:
        yield
    finally:
        state.set_meta("busy", "")


def look(box: Mailbox, state: State, config: Config) -> None:
    """Keep the statistics up to date. Reads only, so it goes on while sorting is paused."""
    if not state.get_meta("history_at"):
        scan(box, state, config.unsubscribe.window_days)
    now = time.time()
    watch_opens(box, state, now, now - float(state.get_meta("last_look") or 0))
    state.set_meta("last_look", str(now))


def stay(box: Mailbox, state: State, password: str, address: str, tried: set[int], working, pause, ask=None) -> None:
    """Look after one connection until it breaks. Settings are read again every time, so changes apply at once."""
    more, next_tidy, labels = False, 0.0, None
    while True:
        config = cfg.load()
        if config.email != address:
            return  # connect again as the new address
        if config.categories.labels != labels:
            labels = config.categories.labels
            box.create_labels(labels)
        more = box.has_new_mail() or more
        look(box, state, config)
        if state.take("unhide"):
            unhide(box, state, config)
        if state.take("tidy"):
            next_tidy = 0.0
        asked, paused = state.take("sort"), state.get_meta("paused") == "1"
        if asked or (not paused and is_due(state, config.run.min_hours_between_runs)):
            with busy(state, "Sorting your mail"):
                run(box, state, config, password, ask=ask)
            more, next_tidy = False, time.time() + TIDY_EVERY
        elif not paused:
            if time.time() >= next_tidy:
                tidy(box, state, config)
                next_tidy = time.time() + TIDY_EVERY
            if more and config.watch.on_arrival:
                with busy(state, "Sorting new mail"):
                    more = sort_arrivals(box, state, config, tried, ask)
        working()
        pause(config.watch.every_minutes * 60)


def watch(state: State, *, pause=time.sleep, connect=Mailbox.connect, ask=None) -> None:
    """Runs until it is stopped. Any problem is logged and tried again, after longer and longer pauses."""
    tried: set[int] = set()
    failures = 0
    state.set_meta("busy", "")  # in case the last one was stopped half-way

    def working() -> None:
        nonlocal failures
        failures = 0
        if state.get_meta("last_error"):
            state.set_meta("last_error", "")

    while True:
        try:
            config = cfg.load()
            password = cfg.get_password(config.email)
            with connect(config.email, password) as box:
                log.info("Connected to Gmail, watching for new mail")
                stay(box, state, password, config.email, tried, working, pause, ask)
        except Exception as e:  # Gmail drops every connection in the end, and a PC sleeps or loses its Wi-Fi
            wait = min(30 * 2**failures, LONGEST_PAUSE)
            failures = min(failures + 1, 10)
            log.warning("%s. Trying again in %g minutes", e or repr(e), wait / 60)
            log.debug("Details", exc_info=True)
            state.set_meta("last_error", str(e) or repr(e))
            pause(wait)

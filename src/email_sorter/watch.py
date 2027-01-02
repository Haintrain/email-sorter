"""Stay connected to Gmail and sort mail as it arrives. Also does the daily run, so nothing else has to be scheduled."""

from __future__ import annotations

import logging
import random
import time
from contextlib import contextmanager

from . import config as cfg
from . import layer
from .config import Config
from .contract import AIRefused, MailBox, MailRefused
from .run import is_due, note_refusal, run, scan, sort_these, tidy, unhide, unsorted, watch_opens
from .state import State

TIDY_EVERY = 15 * 60  # seconds between checks for label changes and read mail, which use no AI
LONGEST_PAUSE = 3600  # seconds between tries while something is wrong

log = logging.getLogger("email_sorter")


def over_limit(state: State, config: Config) -> bool:
    return bool(config.watch.daily_tokens) and state.usage(1)[1] >= config.watch.daily_tokens


def sort_arrivals(box: MailBox, state: State, config: Config, tried: set[int], ask=None) -> bool:
    """Sort one batch of new mail. Returns whether more is waiting.

    `tried` keeps an email the AI cannot sort from being paid for again and again: the daily run retries it.
    """
    if layer.ai_problem(config):
        return False
    waiting = [m for m in unsorted(box, state, config) if m.msgid not in tried]
    if not waiting:
        return False
    if over_limit(state, config):
        log.info("Daily token limit reached, so %d new emails wait for the daily run", len(waiting))
        return False
    if state.get_meta("ai_refused"):
        log.info("The AI refused earlier, so %d new emails wait for the daily run", len(waiting))
        return False
    batch = waiting[: config.ai.batch_size]
    try:
        counts = sort_these(box, state, config, batch, ask=ask)
    except AIRefused as e:
        note_refusal(state, e)
        return False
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


def look(box: MailBox, state: State, config: Config) -> None:
    """Keep the statistics up to date. Reads only, so it goes on while sorting is paused."""
    if not state.get_meta("history_at"):
        scan(box, state, config.unsubscribe.window_days)
    now = time.time()
    watch_opens(box, state, now, now - float(state.get_meta("last_look") or 0))
    state.set_meta("last_look", str(now))


def stay(box: MailBox, state: State, address: str, tried: set[int], working, pause, ask=None) -> None:
    """Look after one connection until it breaks. Settings are read again every time, so changes apply at once."""
    more, next_tidy, labels = False, 0.0, None
    while True:
        config = cfg.load()
        if config.email != address or not layer.mail_allowed(config):
            return  # connect again as the new address, or not at all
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
        if asked:
            state.set_meta("ai_refused", "")  # the user wants it tried again
        if asked or (not paused and is_due(state, config.run.min_hours_between_runs)):
            with busy(state, "Sorting your mail"):
                run(box, state, config, ask=ask)
            more, next_tidy = False, time.time() + TIDY_EVERY
        elif not paused:
            if time.time() >= next_tidy:
                tidy(box, state, config)
                next_tidy = time.time() + TIDY_EVERY
            if more and config.watch.on_arrival:
                with busy(state, "Sorting new mail"):
                    more = sort_arrivals(box, state, config, tried, ask)
        working()
        pause(config.watch.every_minutes * 60 * random.uniform(1, 1.2))


def watch(state: State, *, pause=time.sleep, connect=None, ask=None) -> None:
    """Runs until it is stopped. Any problem is logged and tried again, after longer and longer pauses.

    Except a refused sign-in: that waits for the user, who connects again or presses Sort now.
    """
    tried: set[int] = set()
    failures = 0
    state.set_meta("busy", "")  # in case the last one was stopped half-way
    state.set_meta("mail_refused", "")  # one try per start

    def working() -> None:
        nonlocal failures
        failures = 0
        if state.get_meta("last_error"):
            state.set_meta("last_error", "")

    while True:
        try:
            config = cfg.load()
            with layer.open_mail(config, connect) as box:
                log.info("Connected to Gmail, watching for new mail")
                stay(box, state, config.email, tried, working, pause, ask)
        except MailRefused as e:
            log.error("%s", e)
            state.set_meta("last_error", str(e))
            state.set_meta("mail_refused", str(e))
            while state.get_meta("mail_refused"):
                pause(60)
            failures = 0
        except Exception as e:  # Gmail drops every connection in the end, and a PC sleeps or loses its Wi-Fi
            wait = min(30 * 2**failures, LONGEST_PAUSE)
            failures = min(failures + 1, 10)
            log.warning("%s. Trying again in %g minutes", e or repr(e), wait / 60)
            log.debug("Details", exc_info=True)
            state.set_meta("last_error", str(e) or repr(e))
            pause(wait)

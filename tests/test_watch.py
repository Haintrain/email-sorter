import time

import pytest
from test_run import FakeBox, everything_is, mail

from email_sorter import config as cfg
from email_sorter import run as r
from email_sorter import watch as w
from email_sorter.contract import INBOX, AIError, AIRefused, MailLost, MailRefused, Reply
from email_sorter.state import State


class Stop(BaseException):
    """Ends the endless loop."""


class WatchedBox(FakeBox):
    arrived = True

    def has_new_mail(self):
        now, self.arrived = self.arrived, False
        return now

    def receive(self, *mails):
        self.mails |= {m.uid: m for m in mails}
        self.arrived = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    monkeypatch.setenv(cfg.PASSWORD_ENV, "pw")
    settings()
    s = State(":memory:")
    s.set_meta("last_success", str(time.time()))  # the daily run is done, unless a test says otherwise
    yield s
    s.close()


@pytest.fixture(autouse=True)
def exact_pauses(monkeypatch):
    monkeypatch.setattr(w.random, "uniform", lambda low, high: low)


def settings(extra=""):
    cfg.settings_file().write_text(f'email = "me@x.example"\n[unsubscribe]\nmode = "off"\n{extra}', encoding="utf-8")


def go(box, state, *steps, ask=None, connect=None):
    """Watch, doing one step at every pause, and give back how long the pauses were."""
    pauses, left = [], list(steps)

    def pause(seconds):
        pauses.append(seconds)
        if not left:
            raise Stop
        left.pop(0)()

    with pytest.raises(Stop):
        w.watch(state, pause=pause, connect=connect or (lambda *_: box), ask=ask or everything_is("Jobs", "3 Low"))
    return pauses


def test_mail_is_sorted_when_it_arrives_and_the_ai_is_left_alone_otherwise(state):
    box, asked = WatchedBox([]), []

    def ask(prompt, schema):
        asked.append(prompt)
        return everything_is("Jobs", "3 Low")(prompt, schema)

    go(box, state, lambda: box.receive(mail(1), mail(2)), lambda: None, lambda: None, ask=ask)
    assert len(asked) == 1 and all("Type/Jobs" in m.labels for m in box.mails.values())


def test_more_than_one_batch_is_worked_through(state):
    settings("[ai]\nbatch_size = 2\n")
    box = WatchedBox([mail(i) for i in range(1, 6)])
    go(box, state, lambda: None, lambda: None)
    assert all("Type/Jobs" in m.labels for m in box.mails.values())


def test_the_daily_run_happens_too(state):
    state.set_meta("last_success", "0")
    go(WatchedBox([mail(1)]), state)
    assert float(state.get_meta("last_success")) > 0 and state.is_sorted(1001)


def test_mail_waits_once_the_daily_tokens_are_used(state):
    settings("[watch]\ndaily_tokens = 1000\n")
    box = WatchedBox([mail(1)])

    def expensive(prompt, schema):
        return Reply.of(everything_is("Jobs", "3 Low")(prompt, schema), 900, 100)

    go(box, state, lambda: box.receive(mail(2)), ask=expensive)
    assert state.is_sorted(1001) and not state.is_sorted(1002) and state.usage(1) == (1, 1000)


def test_an_email_the_ai_cannot_sort_is_not_paid_for_again(state):
    box, asked = WatchedBox([mail(1)]), []
    go(box, state, lambda: box.receive(), lambda: box.receive(), ask=lambda p, s: asked.append(p) or '{"emails": []}')
    assert len(asked) == 1


def test_problems_are_retried_with_longer_pauses_and_then_forgotten(state):
    box, tries = WatchedBox([mail(1)]), []

    def connect(*_):
        tries.append(1)
        if len(tries) <= 2:
            raise OSError("no Wi-Fi")
        box.arrived = True
        return box

    def ask(prompt, schema):
        if len(tries) == 3:
            raise AIError("limit reached")
        return everything_is("Jobs", "3 Low")(prompt, schema)

    seen = []
    pauses = go(box, state, *[lambda: seen.append(state.get_meta("last_error"))] * 3, ask=ask, connect=connect)
    assert pauses == [30, 60, 120, 60] and seen == ["no Wi-Fi", "no Wi-Fi", "limit reached"]
    assert state.get_meta("last_error") == "" and state.is_sorted(1001)


def test_changed_settings_apply_without_a_restart(state):
    box = WatchedBox([])

    def change():
        settings('[run]\nhide = ["Jobs"]\n')
        box.receive(mail(1))

    go(box, state, change)
    assert INBOX not in box.mails[1].labels and "Type/Jobs" in box.mails[1].labels


def test_paused_means_nothing_is_sorted_until_asked(state):
    state.set_meta("paused", "1")
    state.set_meta("last_success", "0")
    box, seen = WatchedBox([mail(1)]), []
    go(box, state, lambda: (seen.append(state.is_sorted(1001)), state.ask("sort")), lambda: box.receive(mail(2)))
    assert seen == [False] and state.is_sorted(1001) and not state.is_sorted(1002)


def test_once_a_day_leaves_new_mail_for_the_daily_run(state):
    settings("[watch]\non_arrival = false\n")
    box = WatchedBox([mail(1)])
    go(box, state, lambda: state.set_meta("last_success", "0") if not state.is_sorted(1001) else None)
    assert state.is_sorted(1001)
    go(box, state, lambda: box.receive(mail(2)), lambda: None)
    assert not state.is_sorted(1002)


def test_showing_a_label_again_puts_its_mail_back(state):
    settings('[run]\nhide = ["Jobs"]\n')
    box = WatchedBox([mail(1)])

    def show():
        assert INBOX not in box.mails[1].labels
        settings()
        state.ask("unhide")

    go(box, state, show)
    assert INBOX in box.mails[1].labels


def test_after_a_refusal_the_ai_is_left_alone_until_the_user_asks(state):
    box, asked = WatchedBox([mail(1)]), []

    def ask(prompt, schema):
        asked.append(prompt)
        if len(asked) == 1:
            raise AIRefused("usage limit reached")
        return everything_is("Jobs", "3 Low")(prompt, schema)

    seen = []
    go(box, state, lambda: box.receive(mail(2)), lambda: (seen.append(len(asked)), state.ask("sort")), ask=ask)
    assert seen == [1] and len(asked) == 2 and state.is_sorted(1001) and state.is_sorted(1002)


@pytest.mark.parametrize("paused", [False, True])
def test_mail_that_waits_for_a_limit_is_sorted_when_it_ends(state, paused):
    box, asked = WatchedBox([mail(1)]), []

    def ask(prompt, schema):
        asked.append(prompt)
        if len(asked) == 1:
            raise AIRefused("usage limit reached", time.time() + 3600)
        return everything_is("Jobs", "3 Low")(prompt, schema)

    def ends():
        state.set_meta("ai_again_at", str(time.time() - 1))
        if paused:
            state.set_meta("paused", "1")

    seen = []
    go(box, state, lambda: None, lambda: (seen.append(len(asked)), ends()), lambda: None, ask=ask)
    assert seen == [1] and state.is_sorted(1001) is not paused and len(asked) == (1 if paused else 2)


def test_an_ai_that_refused_is_not_asked_again_when_gmail_breaks_off_the_run(state, monkeypatch):
    box, asked, scans = WatchedBox([mail(1)]), [], []
    state.set_meta("history_at", str(time.time()))
    state.set_meta("last_success", "0")  # a full run is due

    def ask(prompt, schema):
        asked.append(prompt)
        raise AIRefused("usage limit reached")

    def scan(*_):
        scans.append(len(asked))
        if len(scans) == 1:
            raise MailLost("Gmail closed the connection")

    monkeypatch.setattr(r, "scan", scan)
    pauses = go(box, state, lambda: None, lambda: state.ask("sort"), ask=ask)
    assert pauses == [30, 60, 60]  # tried again after half a minute, and done
    assert scans == [1, 1, 2] and float(state.get_meta("last_success"))  # only Sort now asked again


def test_a_refused_sign_in_is_not_tried_again_by_itself(state):
    box, tries = WatchedBox([mail(1)]), []

    def connect(*_):
        tries.append(1)
        if len(tries) == 1:
            raise MailRefused("wrong password")
        return box

    seen = []
    again = lambda: (seen.append(len(tries)), state.set_meta("mail_refused", ""))  # what Sort now does
    pauses = go(box, state, lambda: None, lambda: None, again, connect=connect)
    assert pauses == [60] * 4 and seen == [1] and state.is_sorted(1001)

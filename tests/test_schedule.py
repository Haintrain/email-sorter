"""Starting the app from a schedule with `email-sorter run`: what it does then is up to its own settings and memory."""

import logging
import time

import pytest
from test_run import FakeBox, everything_is, mail

from email_sorter import cli, layer
from email_sorter import config as cfg
from email_sorter.contract import AIRefused, MailLost

HOUR = 3600


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A host that gives everything in the environment, and the sign-ins to Gmail made there."""
    monkeypatch.setenv(cfg.HOME_ENV, str(tmp_path))
    monkeypatch.setenv(cfg.PASSWORD_ENV, "made-up")
    settings(monkeypatch)
    signed_in = []
    monkeypatch.setattr(layer, "open_mail", lambda config: signed_in.append(1) or box)
    monkeypatch.setattr(layer, "ai_problem", lambda config: None)
    monkeypatch.setattr(layer, "ask_ai", lambda config: everything_is("Jobs", "3 Low"))
    box = MailBox([mail(1)])
    state = cli.open_state()
    yield state, signed_in
    state.close()
    for handler in cli.log.handlers[:]:  # Windows cannot delete an open file
        cli.log.removeHandler(handler)
        if isinstance(handler, logging.FileHandler):
            handler.close()


class MailBox(FakeBox):
    lost = False  # whether the connection breaks after the sorting, when the senders are counted

    def sender_lines(self, uids):
        if self.lost:
            raise MailLost("Gmail closed the connection")
        return super().sender_lines(uids)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def settings(monkeypatch, extra=""):
    monkeypatch.setenv(cfg.SETTINGS_ENV, f'email = "me@x.example"\n[unsubscribe]\nmode = "off"\n{extra}')


def last_run(state, hours):
    state.set_meta("last_success", str(time.time() - hours * HOUR))


def test_a_paused_run_does_not_even_sign_in_until_resumed(host, capsys):
    state, signed_in = host
    assert cli.main(["pause"]) == 0 and cli.main(["run"]) == 0 and cli.main(["status"]) == 0
    assert not signed_in and not state.is_sorted(1001) and capsys.readouterr().out.count("email-sorter resume") == 3
    assert cli.main(["resume"]) == 0 and cli.main(["run"]) == 0
    assert state.is_sorted(1001)


def test_force_sorts_once_and_keeps_the_pause(host):
    state, _ = host
    state.set_paused(True)
    assert cli.main(["run", "--force"]) == 0
    assert state.is_sorted(1001) and state.is_paused()


def test_resuming_tries_again_what_was_refused(host):
    state, _ = host
    state.set_meta("mail_refused", "no")
    state.set_meta("ai_refused", "no")
    assert cli.main(["resume"]) == 0
    assert not state.get_meta("mail_refused") and not state.get_meta("ai_refused")


def test_past_the_daily_tokens_only_the_daily_run_goes_ahead(host, monkeypatch):
    state, _ = host
    settings(monkeypatch, "[run]\nmin_hours_between_runs = 1\n[watch]\ndaily_tokens = 1000\n")
    state.record_usage(1, 900, 100)
    last_run(state, 2)
    assert cli.main(["run"]) == 0 and not state.is_sorted(1001)
    last_run(state, 21)
    assert cli.main(["run"]) == 0 and state.is_sorted(1001)


def test_under_the_daily_tokens_it_runs_as_often_as_set(host, monkeypatch):
    state, _ = host
    settings(monkeypatch, "[run]\nmin_hours_between_runs = 1\n[watch]\ndaily_tokens = 1000\n")
    last_run(state, 2)
    assert cli.main(["run"]) == 0 and state.is_sorted(1001)


def test_after_a_refusal_the_ai_is_asked_once_a_day_however_often_it_runs(host, monkeypatch):
    state, _ = host
    settings(monkeypatch, "[run]\nmin_hours_between_runs = 1\n")
    asked = []

    def refuse(prompt, schema):
        asked.append(1)
        raise AIRefused("usage limit reached")

    monkeypatch.setattr(layer, "ask_ai", lambda config: refuse)
    assert cli.main(["run"]) == 0 and len(asked) == 1
    last_run(state, 2)
    assert cli.main(["run"]) == 0 and len(asked) == 1
    last_run(state, 21)
    assert cli.main(["run"]) == 0 and len(asked) == 2


def limited(monkeypatch, until):
    asked = []

    def refuse(prompt, schema):
        asked.append(1)
        raise AIRefused("usage limit reached", until)

    monkeypatch.setattr(layer, "ask_ai", lambda config: refuse)
    return asked


def test_the_ai_is_tried_once_when_its_limit_ends(host, monkeypatch, capsys):
    state, _ = host
    asked = limited(monkeypatch, time.time() + 2 * HOUR)
    cli.main(["run"])
    assert 2 * HOUR < state.ai_again_at() - time.time() < 2.1 * HOUR
    cli.main(["run"])
    assert len(asked) == 1  # not before the time
    cli.main(["status"])
    assert "asked again after" in capsys.readouterr().out
    state.set_meta("ai_again_at", str(time.time() - 1))
    cli.main(["run"])
    cli.main(["run"])
    assert len(asked) == 2 and state.ai_again_at() is None  # refused again, so it waits for the daily run
    last_run(state, 21)
    cli.main(["run"])
    assert len(asked) == 3 and state.ai_again_at()


def test_waiting_mail_is_sorted_when_the_limit_ends(host, monkeypatch):
    state, _ = host
    limited(monkeypatch, time.time() + HOUR)
    cli.main(["run"])
    state.set_meta("ai_again_at", str(time.time() - 1))
    monkeypatch.setattr(layer, "ask_ai", lambda config: everything_is("Jobs", "3 Low"))
    cli.main(["run"])
    assert state.is_sorted(1001) and not state.get_meta("ai_refused") and state.ai_again_at() is None


def test_the_end_of_a_limit_does_not_lift_the_daily_token_limit(host, monkeypatch):
    state, _ = host
    asked = limited(monkeypatch, time.time() + HOUR)
    settings(monkeypatch, "[watch]\ndaily_tokens = 1000\n")
    cli.main(["run"])
    state.set_meta("ai_again_at", str(time.time() - 1))
    state.record_usage(1, 1000, 0)
    cli.main(["run"])
    assert len(asked) == 1


def test_a_very_short_limit_is_not_tried_every_minute(host, monkeypatch):
    state, _ = host
    limited(monkeypatch, time.time() + 1)
    cli.main(["run"])
    assert state.ai_again_at() - time.time() > 800


@pytest.fixture
def refused_then_lost(host, monkeypatch):
    """A full run in which the AI refused and then Gmail failed. Gives the memory and how often the AI was asked."""
    state, _ = host
    asked = []

    def refuse(prompt, schema):
        asked.append(1)
        raise AIRefused("usage limit reached")

    monkeypatch.setattr(layer, "ask_ai", lambda config: refuse)
    monkeypatch.setattr(MailBox, "lost", True)
    assert cli.main(["run"]) == 1 and len(asked) == 1 and not state.get_meta("last_success")
    return state, asked


def test_a_run_repeated_after_gmail_failed_leaves_out_the_ai_that_refused(refused_then_lost, monkeypatch):
    state, asked = refused_then_lost
    assert cli.main(["run"]) == 1 and len(asked) == 1
    monkeypatch.setattr(MailBox, "lost", False)
    assert cli.main(["run"]) == 0 and len(asked) == 1
    assert state.get_meta("last_success") and state.get_meta("history_at")  # the rest of the run is done
    assert state.get_meta("ai_refused") and not state.is_sorted(1001)
    last_run(state, 21)
    monkeypatch.setattr(layer, "ask_ai", lambda config: everything_is("Jobs", "3 Low"))
    assert cli.main(["run"]) == 0 and state.is_sorted(1001) and not state.get_meta("ai_refused")


def test_the_ai_is_asked_again_a_day_later_even_if_gmail_kept_failing(refused_then_lost):
    state, asked = refused_then_lost
    state.set_meta("run_refused_at", str(time.time() - 21 * HOUR))
    assert cli.main(["run"]) == 1 and len(asked) == 2
    assert cli.main(["run"]) == 1 and len(asked) == 2


@pytest.mark.parametrize("commands", [[["run", "--force"]], [["resume"], ["run"]]])
def test_the_user_can_have_the_ai_asked_again_at_once(refused_then_lost, commands):
    _, asked = refused_then_lost
    for command in commands:
        cli.main(command)
    assert len(asked) == 2


def test_the_daily_run_asks_an_ai_that_refused_on_arrival(host):
    state, _ = host
    state.set_meta("ai_refused", "usage limit reached")
    last_run(state, 21)
    assert cli.main(["run"]) == 0 and state.is_sorted(1001)

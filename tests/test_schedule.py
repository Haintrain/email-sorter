"""Starting the app from a schedule with `email-sorter run`: what it does then is up to its own settings and memory."""

import logging
import time

import pytest
from test_run import FakeBox, everything_is, mail

from email_sorter import cli, layer
from email_sorter import config as cfg
from email_sorter.contract import AIRefused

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

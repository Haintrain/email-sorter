"""What the app says when it cannot start: a port or a data folder that cannot be used."""

import logging
import os
import socket
import sys

import pytest

from email_sorter import app, cli, panel
from email_sorter import config as cfg


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv(cfg.HOME_ENV, str(tmp_path))
    yield tmp_path
    for handler in cli.log.handlers[:]:  # start_logging keeps the file open, and Windows cannot delete an open file
        cli.log.removeHandler(handler)
        if isinstance(handler, logging.FileHandler):
            handler.close()


@pytest.fixture
def no_folder(tmp_path, monkeypatch):
    """A data folder that no system can make, because a file is in the way. Like a missing drive, mkdir raises OSError."""
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setenv(cfg.HOME_ENV, str(tmp_path / "file" / "data"))
    return tmp_path / "file" / "data"


@pytest.fixture
def started(monkeypatch):
    """Whether the app was started in the background. It never really is, because that could be the installed one."""
    calls = []
    monkeypatch.setattr(app, "_start", lambda: calls.append(1))
    monkeypatch.setattr(app, "START_SECONDS", 0)
    return calls


def test_a_taken_port_is_explained_in_the_log(home, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)  # as in the scheduled task, which has no window
    monkeypatch.setattr(sys, "stderr", None)
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = str(other.getsockname()[1])
        monkeypatch.setenv(panel.PORT_ENV, port)
        monkeypatch.setattr(app, "is_running", lambda: False)  # it would wait for the other program to answer
        assert cli.main(["app"]) == 1
    text = (home / "email-sorter.log").read_text(encoding="utf-8")
    assert "ERROR" in text and f"Port {port}" in text and panel.PORT_ENV in text


@pytest.mark.parametrize("port", ["x", "0", "-1", "65536"])
def test_a_port_that_is_no_port_is_explained(home, monkeypatch, started, capsys, port):
    monkeypatch.setenv(panel.PORT_ENV, port)
    assert cli.main(["app"]) == 1 and cli.main(["open"]) == 1
    assert panel.PORT_ENV in (home / "email-sorter.log").read_text(encoding="utf-8")
    assert panel.PORT_ENV in capsys.readouterr().err and not started


@pytest.mark.parametrize("command", ["open", "app", "status"])
def test_a_data_folder_that_cannot_be_made_is_named(no_folder, started, capsys, command):
    assert cli.main([command]) == 1
    said = capsys.readouterr().err
    assert str(no_folder) in said and cfg.HOME_ENV in said and not started


@pytest.mark.skipif(os.name != "nt", reason="the Start menu is on Windows")
@pytest.mark.parametrize("problem", ["folder", "file"])
def test_the_start_menu_shows_a_message(tmp_path, no_folder, started, monkeypatch, problem):
    import ctypes

    if problem == "file":  # the folder is there, but the app's key in it cannot be read
        monkeypatch.setenv(cfg.HOME_ENV, str(tmp_path))
        no_folder = tmp_path / "panel.key"
        no_folder.mkdir()
    shown = []
    monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW", lambda _, text, title, style: shown.append(text))
    monkeypatch.setattr(sys, "stderr", None)
    assert cli.main(["open"]) == 1
    assert len(shown) == 1 and no_folder.name in shown[0] and not started
    assert problem == "file" or (str(no_folder) in shown[0] and cfg.HOME_ENV in shown[0])

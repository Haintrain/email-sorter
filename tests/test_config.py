import os
import subprocess
import sys

import pytest

from email_sorter import cli
from email_sorter import config as cfg


def test_what_you_tell_it_reaches_the_settings(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('email = "me@x.example"\nabout_me = "I am studying"\n', encoding="utf-8")
    assert cli.main(["tell", "Creator posts\nare 2 Worth reading"]) == 0
    cli.main(["tell", "Café mail is 3 Low"])
    assert cfg.load().about_me == "I am studying\nCreator posts are 2 Worth reading\nCafé mail is 3 Low"
    assert "Café" in capsys.readouterr().out


def test_settings_from_before_this_version_still_work():
    config = cfg.parse('email = "me@x.example"\n[ai]\nbackend = "auto"\nmodel = "claude-sonnet-5-6"\nbatch_size = 25\n')
    assert config.ai.model == "claude-sonnet-5-6" and config.categories == cfg.Categories()


def test_importance_keeps_the_order_of_the_file():
    levels = cfg.parse('email = "a"\n[importance]\n"Z" = "1"\n"M" = "2"\n"B" = "3"\n"A" = "4"').categories
    assert (levels.urgent, levels.read, levels.low, levels.noise) == ("Z", "M", "B", "A")


@pytest.mark.parametrize(
    "section",
    ['[types]\nA = "x"', '[types]\nA = "x"\na = "y"', '[types]\nA = 1\nB = "x"', '[types]\n"A/" = "x"\nB = "x"',
     '[types]\n" A" = "x"\nB = "x"', '[importance]\nA = "x"\nB = "x"', "types = 3",
     '[modules]\nallowed = "gmail"', "[unsubscribe]\ndaily_limit = -1", '[ai]\nbackend = "endpoint"\nmodel = "m"', '[ai]\nbackend = "ollama"', "[ai]\nbatch_size = 0",
     '[ai]\nbase_url = "https://x.example"'],
)  # fmt: skip
def test_settings_that_cannot_work_are_refused(section):
    with pytest.raises(cfg.ConfigError):
        cfg.parse(f'email = "me@x.example"\n{section}\n')


@pytest.mark.parametrize("url", ["http://api.x.example/v1", "ftp://x.example", "api.x.example", "https://key@x.example", ""])
def test_unsafe_addresses_are_refused(url):
    with pytest.raises(cfg.ConfigError):
        cfg.clean_url(url)


def test_addresses_are_accepted_as_providers_write_them():
    assert cfg.clean_url(" https://api.x.example/v1/chat/completions ") == "https://api.x.example/v1"
    for local in ("http://localhost:1234/v1", "http://192.168.1.5:11434", "http://[::1]:80", "http://tower.local:1234"):
        assert cfg.clean_url(local + "/") == local


def test_choosing_an_ai_changes_only_its_section():
    text = open("config.example.toml", encoding="utf-8").read()
    new = cfg.with_ai(text, cfg.AIConfig("ollama", "qwen", "http://localhost:11434", 5))
    assert cfg.parse(new).ai == cfg.AIConfig("ollama", "qwen", "http://localhost:11434", 5)
    assert "# how far back to look" in new and new.count("backend =") == 1
    assert cfg.parse(cfg.with_ai('email = "a"', cfg.AIConfig(model="m"))).ai.model == "m"


def test_edit_writes_the_lists_out_once(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    path = tmp_path / "config.toml"
    path.write_text('\ufeffemail = "me@x.example"\n', encoding="utf-8")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: None)
    assert cli.main(["edit"]) == 0
    once = path.read_text(encoding="utf-8")
    assert '"Jobs" = ' in once and cfg.load().categories == cfg.Categories()
    assert cli.main(["edit"]) == 0 and path.read_text(encoding="utf-8") == once
    path.write_text('email = "a"\n[types]\n', encoding="utf-8")
    assert cli.main(["edit"]) == 1  # still opens the editor, and says what is wrong
    assert "email-sorter edit" in capsys.readouterr().err


def test_emoji_do_not_stop_an_output_that_cannot_show_them(tmp_path):
    env = {**os.environ, "EMAIL_SORTER_HOME": str(tmp_path), "PYTHONIOENCODING": "cp1252", "PYTHONPATH": "src"}
    done = subprocess.run([sys.executable, "-m", "email_sorter", "tell", "Hi 👋"], env=env, capture_output=True)
    assert done.returncode == 0 and b"Hi ?" in done.stdout


def test_a_server_can_give_everything_in_its_environment(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    monkeypatch.setenv(cfg.SETTINGS_ENV, 'email = "me@x.example"\n[ai]\nbackend = "ollama"\nmodel = "m"\nbase_url = "http://ollama:11434"')
    monkeypatch.setenv(cfg.PASSWORD_ENV, "abcd efgh")
    assert cfg.load().ai.base_url == "http://ollama:11434" and cfg.get_password("me@x.example") == "abcdefgh"
    assert cli.main(["hide", "4 Noise"]) == 1 and cfg.SETTINGS_ENV in capsys.readouterr().err
    assert not (tmp_path / "config.toml").exists()


def test_a_machine_without_a_credential_store_says_what_to_set(monkeypatch):
    def none(*_):
        raise cfg.keyring.errors.NoKeyringError

    monkeypatch.delenv(cfg.PASSWORD_ENV, raising=False)
    monkeypatch.setattr(cfg.keyring, "get_password", none)
    with pytest.raises(cfg.ConfigError, match=cfg.PASSWORD_ENV):
        cfg.get_password("me@x.example")


def test_hide_changes_only_its_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    path = tmp_path / "config.toml"
    path.write_text(open("config.example.toml", encoding="utf-8").read(), encoding="utf-8")
    assert cli.main(["hide", "3 Low", "Promotions"]) == 0
    assert cfg.load().hidden == {"3 Low", "Promotions"} and "# how far back to look" in path.read_text(encoding="utf-8")
    assert cli.main(["hide", "1 Act now"]) == 1 and cli.main(["hide", "Nope"]) == 1
    assert cfg.load().hidden == {"3 Low", "Promotions"}
    assert cfg.parse('email = "a"\n[run]\narchive_noise = true').hidden == {"4 Noise"}


@pytest.mark.parametrize("line", ["every_minutes = 0", "every_minutes = true", "daily_tokens = -1", 'daily_tokens = "x"', "other = 1"])
def test_watch_settings_that_cannot_work_are_refused(line):
    with pytest.raises(cfg.ConfigError):
        cfg.parse(f'email = "a"\n[watch]\n{line}')

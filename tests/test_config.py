from email_sorter import cli
from email_sorter import config as cfg


def test_what_you_tell_it_reaches_the_settings(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('email = "me@x.example"\nabout_me = "I am studying"\n', encoding="utf-8")
    assert cli.main(["tell", "Creator posts\nare 2 Worth reading"]) == 0
    cli.main(["tell", "Café mail is 3 Low"])
    assert cfg.load().about_me == "I am studying\nCreator posts are 2 Worth reading\nCafé mail is 3 Low"
    assert "Café" in capsys.readouterr().out

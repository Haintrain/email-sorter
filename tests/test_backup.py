import io
import sqlite3
import zipfile

import pytest

from email_sorter import backup, cli
from email_sorter import config as cfg
from email_sorter import state as st

SETTINGS = 'email = "me@x.example"\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    def use(name):
        monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path / name))
        return cfg.data_dir()

    return use


def memory(folder):
    return st.State(folder / "state.db")


def fill(folder, subject):
    (folder / "config.toml").write_text(SETTINGS, encoding="utf-8")
    state = memory(folder)
    state.record_sorted(1, "a@b.example", subject, "Jobs", "3 Low")
    return state


def test_everything_goes_along_except_keys_and_what_was_there_is_kept(home, capsys):
    old = home("old")
    fill(old, "from the old PC").close()
    (old / "preferences.txt").write_text("Café mail is 3 Low\n", encoding="utf-8")
    (old / "old-mail.csv").write_text("message_id,received,sender,sender_name\n", encoding="utf-8")
    (old / "other.csv").write_text("mine\n", encoding="utf-8")
    (old / "panel.key").write_text("secret")
    file = old.parent / "export.zip"
    assert cli.main(["export", str(file)]) == 0 and cli.main(["export", str(file)]) == 1  # never over an older one
    assert set(zipfile.ZipFile(file).namelist()) == {"email-sorter.json", "config.toml", "preferences.txt", "old-mail.csv", "state.db"}

    new = home("new")
    open_already = fill(new, "from the new PC")  # as in the app, which keeps running during an import
    assert cli.main(["import", str(file)]) == 0
    assert open_already.verdict(1)["subject"] == "from the old PC" and open_already.get_meta("paused") == "1"
    open_already.record_sorted(2, "a", "still works", "Jobs", "3 Low")
    open_already.close()
    assert cfg.load().about_me == "Café mail is 3 Low" and (new / "old-mail.csv").exists()

    (copy,) = (new / "backups").glob("before-import-*.zip")
    backup.restore(copy.read_bytes())
    state = memory(new)
    assert state.verdict(1)["subject"] == "from the new PC"
    state.close()


def pack(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zipped:
        for name, content in files.items():
            zipped.writestr(name, content)
    return out.getvalue()


def newer():
    db = sqlite3.connect(":memory:")
    db.execute(f"PRAGMA user_version = {st.VERSION + 1}")
    db.execute("CREATE TABLE sorted (x)")
    return db.serialize()


@pytest.mark.parametrize(
    "data, problem",
    [(b"not a zip", "could not be opened"), (pack(x="1"), "not exported"),
     (pack(**{backup.ABOUT: "{}", "../evil.csv": "x"}), "does not belong"), (pack(**{backup.ABOUT: "{}", "panel.key": "x"}), "does not belong"),
     (pack(**{backup.ABOUT: "{}", "config.toml": "nonsense"}), "not valid"), (pack(**{backup.ABOUT: "{}", "state.db": "x" * 200}), "damaged"),
     (pack(**{backup.ABOUT: "{}", "state.db": newer()}), "newer version")],
    ids=["no zip", "other zip", "path", "key", "settings", "memory", "newer"],
)  # fmt: skip
def test_a_bad_import_changes_nothing(home, data, problem):
    folder = home("here")
    fill(folder, "mine").close()
    with pytest.raises(cfg.ConfigError, match=problem):
        backup.restore(data)
    state = memory(folder)
    assert state.verdict(1)["subject"] == "mine" and cfg.read_settings() == SETTINGS and not (folder / "backups").exists()
    state.close()


def test_an_older_file_is_copied_before_it_is_changed(home):
    folder = home("here")
    with sqlite3.connect(folder / "state.db") as db:  # as version 0.6 made it, without a version number
        for statement in st.MIGRATIONS[0].split(";"):
            db.execute(statement)
        db.execute("INSERT INTO meta VALUES ('last_success', '5')")
    db.close()
    for _ in range(2):  # the second time there is nothing left to do
        state = memory(folder)
        assert state.get_meta("last_success") == "5" and state.requests() == (0, 0.0)
        assert state.db.execute("PRAGMA user_version").fetchone()[0] == st.VERSION
        state.close()
    (copy,) = (folder / "backups").glob("state-v0-*.db")
    db = sqlite3.connect(copy)
    assert db.execute("SELECT value FROM meta").fetchone() == ("5",) and db.execute("PRAGMA user_version").fetchone() == (0,)
    db.close()

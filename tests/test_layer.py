"""The rules for modules. See docs/MODULES.md."""

import ast
import sys
import types
from pathlib import Path

import pytest
from test_run import FakeBox, everything_is, mail

from email_sorter import cli, layer, modules
from email_sorter import config as cfg
from email_sorter import run as r
from email_sorter.contract import AIError, AIRefused, MailError
from email_sorter.state import State

APP = Path(layer.__file__).parent
ALLOWED_GMAIL = 'email = "me@x.example"\n[modules]\nallowed = ["gmail"]\n'


def imports(path):
    """Every import in a file, as (how many dots, module, name)."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from ((0, one.name, "") for one in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield from ((node.level, node.module or "", one.name) for one in node.names)


def test_only_the_layer_reaches_modules():
    files = [path for path in APP.glob("*.py") if path.name != "layer.py"]
    assert len(files) > 10
    for path in files:
        for _, module, name in imports(path):
            assert "modules" not in module.split(".") and name != "modules", f"{path.name} reaches past the layer"


def test_modules_know_nothing_of_the_app_but_the_contract():
    files = list((APP / "modules").glob("*.py"))
    assert len(files) > 8
    for path in files:
        for dots, module, name in imports(path):
            assert not module.startswith("email_sorter"), path.name
            if dots == 2:
                assert module == "contract", f"{path.name} reaches past the layer"
            if dots == 1:
                assert module.startswith("_"), f"{path.name} uses another module"


STORAGE = {"state.py", "stats.py", "backup.py"}  # the app's own files that may work on the database
SQL = {"db", "execute", "executemany", "executescript"}


def database_use(code):
    """Every line that opens the database or runs SQL, as (line, what it uses)."""
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            names = {one.name for one in node.names} & {"sqlite3"}
        elif isinstance(node, ast.ImportFrom):
            names = {node.module} & {"sqlite3"}
        elif isinstance(node, ast.Attribute):
            names = {node.attr} & SQL
        elif isinstance(node, ast.Call):  # State(...) needs to know which file it is. open_state() does not
            names = {getattr(node.func, "attr", getattr(node.func, "id", ""))} & {"State"}
        else:
            continue
        yield from ((node.lineno, name) for name in names)


def test_frontends_leave_the_database_to_the_app():
    """Every file but the storage is checked, so a new frontend is too. The test above does the same for modules."""
    assert {name for name in STORAGE if (APP / name).exists()} == STORAGE
    files = {path.name: path for path in APP.glob("*.py") if path.name not in STORAGE}
    assert {"panel.py", "cli.py"} <= files.keys()
    found = [f"{name}:{line} uses {what}" for name, path in files.items() for line, what in database_use(path.read_text(encoding="utf-8"))]
    assert not found, "use the functions in state.py instead: " + ", ".join(found)


@pytest.mark.parametrize("code", ["import sqlite3", "from sqlite3 import connect", "state.db", "x.execute('SELECT 1')", "st.State('file')", "State(path)"])
def test_the_database_check_notices(code):
    assert list(database_use(code))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A second folder for modules, looked through as well."""
    monkeypatch.setattr(modules, "__path__", [*modules.__path__, str(tmp_path)])
    layer._load.cache_clear()
    yield tmp_path
    layer._load.cache_clear()
    for name in [n for n in sys.modules if n.startswith("email_sorter.modules.extra")]:
        del sys.modules[name]


NEW_AI = """
from email_sorter.contract import Module, Preset
MODULE = Module(name="new-ai", kind="ai", title="New", gets="mail", goes_to="nowhere", presets=(Preset(9, "New", "An AI"),),
                uses=frozenset({"key"}), key_server="https://new.example")
def connect(settings):
    return lambda prompt, schema: settings.key if prompt == "key" else 5 if prompt == "odd" else 1 / 0
"""


def test_a_new_module_is_found_and_a_broken_one_is_left_out(folder, monkeypatch):
    (folder / "extra_ai.py").write_text(NEW_AI)
    (folder / "extra_broken.py").write_text("import does_not_exist")
    (folder / "extra_half.py").write_text(NEW_AI.replace("def connect", "def other"))
    assert "new-ai" in layer.modules("ai") and "gmail" in layer.modules("mail")
    assert set(layer.describe(cfg.parse(ALLOWED_GMAIL))["broken"][0]) == {"name", "problem"}
    assert {b["name"] for b in layer.describe(cfg.parse(ALLOWED_GMAIL))["broken"]} == {"extra_broken", "extra_half"}
    assert layer.ai_choices()[-1]["backend"] == "new-ai"

    keys = {"ai:https://new.example": "its own"}
    monkeypatch.delenv(cfg.KEY_ENV, raising=False)
    monkeypatch.setattr(cfg.keyring, "get_password", lambda service, name: keys.get(name, "of another"))
    ask = layer.connect_ai(cfg.AIConfig("new-ai"))
    assert ask("key", {}) == "its own"
    with pytest.raises(AIError, match="empty"):
        ask("odd", {})
    with pytest.raises(AIError, match="new-ai failed"):  # a crash in a module is trouble with an AI, not with the app
        ask("crash", {})


def test_settings_that_name_a_removed_ai_stop_only_the_sorting(tmp_path):
    config = cfg.parse('email = "me@x.example"\n[ai]\nbackend = "gone"\n')
    assert "gone" in layer.ai_problem(config)
    state, box = State(":memory:"), FakeBox([mail(i) for i in range(1, 7)])
    r.run(box, state, config)
    assert state.get_meta("last_success") and not state.is_sorted(1001)
    assert state.sender("n@shop.example")["status"] == "suggested"
    state.close()


def test_without_any_ai_the_rest_of_a_run_still_happens():
    config = cfg.parse('email = "me@x.example"\n[ai]\nbackend = "off"\n')
    state, box = State(":memory:"), FakeBox([mail(i) for i in range(1, 7)])

    def no_ai(*_):
        raise AssertionError("must not be asked")

    r.run(box, state, config, ask=no_ai)
    assert state.sender("n@shop.example") and "Type/Jobs" not in box.mails[1].labels
    state.close()


# --- permission


def test_nothing_is_allowed_until_it_is_named(monkeypatch):
    config = cfg.parse(ALLOWED_GMAIL + '[ai]\nbackend = "ollama"\nmodel = "m"\n')
    with pytest.raises(AIError, match="not allowed"):
        layer.ask_ai(config)
    assert layer.unsubscriber(config) is None and layer.old_mail(config, Path(".")) == []
    with pytest.raises(cfg.ConfigError, match="not allowed"):
        layer.open_mail(cfg.parse('email = "a"\n[modules]\nallowed = []'), lambda *_: pytest.fail("opened"))


def test_settings_from_before_permissions_keep_what_they_used():
    text = '# mine\nemail = "me@x.example"\n[ai]\nbackend = "ollama"\nmodel = "m"\n'
    config = cfg.parse(text)
    assert not layer.ai_problem(config) and layer.mail_allowed(config) and layer.unsubscriber(config)
    taken = layer.with_permission(text, "one-click", False)
    config = cfg.parse(taken)
    assert config.modules.allowed == ["gmail", "junk-list", "ollama"] and "# mine" in taken
    assert layer.unsubscriber(config) is None and not layer.ai_problem(config)
    assert "one-click" in cfg.parse(layer.with_permission(taken, "one-click", True)).modules.allowed
    with pytest.raises(cfg.ConfigError, match="no module"):
        layer.with_permission(text, "nonsense", True)


def test_the_allow_command_says_what_a_module_gets(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(ALLOWED_GMAIL, encoding="utf-8")
    assert cli.main(["allow", "one-click"]) == 0
    shown = capsys.readouterr().out
    assert "[x] one-click" in shown and "[ ] codex" in shown and "goes to Anthropic" in shown
    cli.main(["allow", "one-click", "--undo"])
    assert cfg.load().modules.allowed == ["gmail"]


def test_a_mail_module_has_to_do_everything(monkeypatch):
    code = types.SimpleNamespace(MODULE=layer.modules()["gmail"], connect=lambda *_: object())
    monkeypatch.setattr(layer, "_first", lambda kind: code)
    with pytest.raises(MailError, match="everything"):
        layer.connect_mail("a", "b")


def test_a_refusal_does_not_stop_the_rest_of_the_run():
    state, box = State(":memory:"), FakeBox([mail(i) for i in range(1, 7)])

    def refuse(*_):
        raise AIRefused("limit reached")

    config = cfg.Config("me@x.example")
    r.run(box, state, config, ask=refuse)
    assert state.get_meta("ai_refused") == "limit reached" and state.get_meta("last_success")
    assert state.sender("n@shop.example")["status"] == "suggested"
    r.run(box, state, config, ask=everything_is("Jobs", "3 Low"))
    assert state.get_meta("ai_refused") == "" and state.is_sorted(1001)
    state.close()

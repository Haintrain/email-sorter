import http.server
import json
import sys
import threading
import time
from datetime import datetime

import pytest

from email_sorter import cli, layer
from email_sorter import config as cfg
from email_sorter.config import AIConfig
from email_sorter.contract import AIError, AIRefused
from email_sorter.modules import _claude, _program, claude_code, codex

ANSWER = '{"emails": [{"id": 0, "type": "Money", "importance": "1 Act now"}]}'
unix_only = pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script")


@pytest.fixture
def server():
    """A small web server. `replies` maps a path to a function from the request to (status, answer, headers)."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            self.server.seen.append((self.path, body, self.headers.get("Authorization")))
            status, answer, headers = self.server.replies.get(self.path, lambda b: (404, {}, {}))(body)
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

        do_GET = do_POST

        def log_message(self, *args):
            pass

    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    web.seen, web.replies, web.url = [], {}, f"http://127.0.0.1:{web.server_port}/v1"
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield web
    web.shutdown()
    web.server_close()


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    saved = {}
    monkeypatch.delenv("EMAIL_SORTER_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(cfg.keyring, "get_password", lambda service, name: saved.get(name))
    monkeypatch.setattr(cfg.keyring, "set_password", lambda service, name, value: saved.update({name: value}))
    return saved


def completion(text):
    return 200, {"choices": [{"message": {"content": text}}]}, {}


def endpoint(server):
    return layer.connect_ai(AIConfig("endpoint", "some-model", server.url))


def test_endpoint_sends_the_schema_and_the_key_for_that_server(server):
    server.replies["/v1/chat/completions"] = lambda body: completion(ANSWER)
    cfg.set_ai_key(server.url, "secret")
    reply = endpoint(server)("héllo", {"type": "object"})
    assert reply == ANSWER and (reply.input, reply.output) == (0, 0)
    ((_, body, auth),) = server.seen
    assert auth == "Bearer secret" and body["model"] == "some-model" and body["messages"][0]["content"] == "héllo"
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert cfg.ai_key("https://other.example/v1") is None


def test_endpoint_without_schema_support_is_asked_plainly_from_then_on(server):
    server.replies["/v1/chat/completions"] = lambda b: (400, {}, {}) if "response_format" in b else completion(ANSWER)
    ask = endpoint(server)
    assert ask("a", {}) == ask("b", {}) == ANSWER
    assert ["response_format" in body for _, body, _ in server.seen] == [True, False, False]


def test_redirects_are_not_followed(server):
    server.replies["/v1/chat/completions"] = lambda b: (302, {}, {"Location": "/elsewhere"})
    with pytest.raises(AIError, match="302"):
        endpoint(server)("a", {})
    assert len(server.seen) == 1


@pytest.mark.parametrize(
    "reply, problem",
    [((401, {"error": "bad key secret"}, {}), r"refused the API key.*\(key\)"), ((429, {}, {}), "429"), ((200, b"<html>", {}), "JSON"),
     ((200, [], {}), "form"), ((200, {"choices": []}, {}), "form"), (completion(None), "empty")],
)  # fmt: skip
def test_endpoint_problems_are_explained(server, reply, problem):
    cfg.set_ai_key(server.url, "secret")
    server.replies["/v1/chat/completions"] = lambda body: reply
    with pytest.raises(AIError, match=problem) as error:
        endpoint(server)("a", {})
    assert "secret" not in str(error.value)


def test_a_local_server_that_is_off_is_explained():
    with pytest.raises(AIError, match="Is the program running"):
        layer.connect_ai(AIConfig("endpoint", "m", "http://127.0.0.1:9/v1"))("a", {})


def test_ollama_gets_room_for_the_whole_prompt(server):
    server.replies["/api/chat"] = lambda body: (200, {"message": {"content": ANSWER}}, {})
    ask = layer.connect_ai(AIConfig("ollama", "qwen", server.url.removesuffix("/v1")))
    assert ask("short", {"a": 1}) == ANSWER and ask("x" * 30_000, {}) == ANSWER
    assert [body["options"]["num_ctx"] for _, body, _ in server.seen] == [8192, 16384]
    assert server.seen[0][1]["format"] == {"a": 1} and server.seen[0][1]["stream"] is False


def fake_program(tmp_path, monkeypatch, module, code):
    path = tmp_path / "program"
    path.write_text(f"#!{sys.executable}\nimport json, os, sys\nargs = sys.argv[1:]\n{code}\n")
    path.chmod(0o755)
    monkeypatch.setattr(module, "find", lambda: str(path))


@unix_only
def test_claude_code_runs_without_tools_coding_instructions_or_api_key(tmp_path, monkeypatch):
    answer = "json.dumps([args, sys.stdin.read(), 'ANTHROPIC_API_KEY' in os.environ])"
    fake_program(tmp_path, monkeypatch, claude_code, f"print(json.dumps({{'is_error': False, 'result': {answer}}}))")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    args, stdin, has_key = json.loads(layer.connect_ai(AIConfig())("héllo", {}))
    assert args[args.index("--tools") + 1] == "" and args[args.index("--system-prompt") + 1] == _claude.SYSTEM
    assert args[args.index("--model") + 1] == _claude.MODEL
    assert stdin == "héllo" and not has_key
    assert "other" in json.loads(layer.connect_ai(AIConfig(model="other"))("x", {}))[0]


@unix_only
def test_claude_code_errors_are_reported(tmp_path, monkeypatch):
    fake_program(tmp_path, monkeypatch, claude_code, "print('{\"is_error\": true, \"result\": \"Not signed in\"}')")
    with pytest.raises(AIError, match="Not signed in"):
        layer.connect_ai(AIConfig("claude-code"))("x", {})


@unix_only
def test_codex_runs_read_only_with_its_tools_off(tmp_path, monkeypatch):
    fake_program(tmp_path, monkeypatch, codex, """
def value(flag): return args[args.index(flag) + 1]
seen = [args, sys.stdin.read(), json.load(open(value("--output-schema"))), os.listdir("."), "OPENAI_API_KEY" in os.environ]
json.dump(seen, open(value("--output-last-message"), "w"))""")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    args, stdin, schema, files, has_key = json.loads(layer.connect_ai(AIConfig("codex"))("héllo", {"a": 1}))
    assert args[args.index("--sandbox") + 1] == "read-only" and args[args.index("--web-search") + 1] == "disabled"
    assert {args[i + 1] for i, a in enumerate(args) if a == "--disable"} == set(codex.CODEX_OFF)
    assert "--model" not in args and stdin == "héllo" and schema == {"a": 1} and files == [] and not has_key


@unix_only
def test_codex_errors_are_reported(tmp_path, monkeypatch):
    fake_program(tmp_path, monkeypatch, codex, "sys.exit('Unknown feature flag: shell_tool')")
    with pytest.raises(AIError, match="Unknown feature flag(.|\n)*update Codex"):
        layer.connect_ai(AIConfig("codex"))("x", {})


def test_nothing_set_up_says_what_to_do(monkeypatch):
    monkeypatch.setattr(claude_code, "find", lambda: None)
    with pytest.raises(AIError, match="email-sorter ai"):
        layer.connect_ai(AIConfig())


def choose(monkeypatch, tmp_path, answers, key=""):
    monkeypatch.setenv("EMAIL_SORTER_HOME", str(tmp_path))
    if not (tmp_path / "config.toml").exists():
        (tmp_path / "config.toml").write_text('email = "me@x.example"\n', encoding="utf-8")
    left = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(left))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": key)
    return cli.main(["ai"])


def test_choosing_an_endpoint_tries_it_then_saves_it(server, keys, tmp_path, monkeypatch, capsys):
    server.replies["/v1/chat/completions"] = lambda body: completion(ANSWER)
    server.replies["/v1/models"] = lambda body: (200, {"data": [{"id": "gpt-x"}]}, {})
    assert choose(monkeypatch, tmp_path, ["3", server.url, "gpt-x", "y"], "secret") == 0
    assert "gpt-x" in capsys.readouterr().out
    assert cfg.load().ai == AIConfig("endpoint", "gpt-x", server.url, 5)
    assert list(keys.values()) == ["secret"] and "secret" not in (tmp_path / "config.toml").read_text(encoding="utf-8")
    assert cli.main(["ai", "--test"]) == 0


def test_an_ai_that_does_not_work_is_not_saved(server, keys, tmp_path, monkeypatch):
    server.replies["/v1/chat/completions"] = lambda body: completion("I like email")
    assert choose(monkeypatch, tmp_path, ["3", server.url, "tiny"], "secret") == 1
    assert cfg.load().ai == AIConfig() and keys == {}
    assert choose(monkeypatch, tmp_path, [""]) == 1


def test_tokens_are_read_from_every_kind_of_server(server, tmp_path, monkeypatch):
    usage = {"usage": {"prompt_tokens": 70, "completion_tokens": 5}}
    server.replies["/v1/chat/completions"] = lambda b: (200, completion(ANSWER)[1] | usage, {})
    server.replies["/api/chat"] = lambda b: (200, {"message": {"content": ANSWER}, "prompt_eval_count": 60, "eval_count": 4}, {})
    replies = [endpoint(server)("a", {}), layer.connect_ai(AIConfig("ollama", "q", server.url.removesuffix("/v1")))("a", {})]
    assert [(r.input, r.output) for r in replies] == [(70, 5), (60, 4)]
    assert _claude.tokens({"input_tokens": 3, "cache_read_input_tokens": 40, "output_tokens": 2}) == (43, 2)
    assert _claude.tokens(None) == (0, 0)


@unix_only
def test_the_gmail_password_is_not_given_to_other_programs(tmp_path, monkeypatch):
    fake_program(tmp_path, monkeypatch, claude_code, "print(json.dumps({'result': str(sorted(os.environ))}))")
    monkeypatch.setenv(cfg.PASSWORD_ENV, "x")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "x")
    names = layer.connect_ai(AIConfig())("x", {})
    assert cfg.PASSWORD_ENV not in names and "CLAUDE_CODE_OAUTH_TOKEN" in names


@unix_only
@pytest.mark.parametrize("said, kind", [("Claude usage limit reached. Resets at 3pm", AIRefused), ("Not logged in. Run /login", AIRefused), ("Out of memory", AIError)])
def test_a_refusal_by_a_program_is_told_from_other_trouble(tmp_path, monkeypatch, said, kind):
    fake_program(tmp_path, monkeypatch, claude_code, f"print(json.dumps({{'is_error': True, 'result': {said!r}}}))")
    with pytest.raises(AIError) as error:
        layer.connect_ai(AIConfig("claude-code"))("x", {})
    assert type(error.value) is kind


@pytest.mark.parametrize("said, ends", [
    ("You've hit your 5-hour limit · resets 3:30pm (Australia/Sydney)", (2026, 12, 30, 15, 30)),
    ("You've hit your 5-hour limit · resets 4:40am (Australia/Sydney)", (2026, 12, 31, 4, 40)),
    ("5-hour limit reached - resets 12am", (2026, 12, 31, 0, 0)),
    ("You've hit your weekly limit · resets Jan 2, 10am", (2027, 1, 2, 10, 0)),
    ("You’ve hit your usage limit. Try again at Jan 3rd, 2027 9:05 AM.", (2027, 1, 3, 9, 5)),
    ("You've hit your limit · resets Feb 31, 10am", None),
    ("You've hit your limit · resets 15pm", None),
    ("Usage limit reached. Try again later", None),
])  # fmt: skip
def test_the_end_of_a_limit_is_read_from_the_message(said, ends):
    now = datetime(2026, 12, 30, 14, 55).timestamp()
    assert _program.limit_ends(said, now) == (ends and datetime(*ends).timestamp())
    assert isinstance(_program.problem(said, said), AIRefused)


@pytest.mark.parametrize("value, wait", [("90", 90), ("Wed, 21 Oct 2015 07:28:00 GMT", None), ("soon", None), ("", None)])
def test_a_server_says_when_to_come_back(server, value, wait):
    server.replies["/v1/chat/completions"] = lambda body: (429, {}, {"Retry-After": value})
    with pytest.raises(AIRefused) as error:
        endpoint(server)("a", {})
    until = error.value.until
    assert until == (1445412480 if "2015" in value else None) if wait is None else abs(until - time.time() - wait) < 5


def test_choosing_an_ai_is_what_allows_it(server, tmp_path, monkeypatch, capsys):
    server.replies["/v1/chat/completions"] = lambda body: completion(ANSWER)
    assert choose(monkeypatch, tmp_path, ["3", server.url, "gpt-x", "n"]) == 1
    assert cfg.load().ai == AIConfig() and "first 500 characters" in capsys.readouterr().out
    assert choose(monkeypatch, tmp_path, ["3", server.url, "gpt-x", "y"]) == 0
    assert "endpoint" in cfg.load().modules.allowed
    assert cli.main(["ai", "--off"]) == 0 and "switched off" in layer.ai_problem(cfg.load())

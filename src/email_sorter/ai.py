"""The ways to reach an AI. Each one takes a prompt and a JSON schema and gives back the AI's text."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .config import ANTHROPIC_URL, KEY_ENV, PASSWORD_ENV, AIConfig, ai_key, is_local

CLAUDE_MODEL = "claude-sonnet-5-6"  # sorting is a light job, so not the largest model
SYSTEM = "You sort email. Answer with only the JSON the user asks for."
OLLAMA_URL = "http://localhost:11434"
TIMEOUT = 600  # seconds for one batch; a local model on a PC without a graphics card is slow



class Reply(str):
    """The AI's text, with the tokens it took if the AI said so. Input includes anything read from a cache."""

    input = output = 0

    @classmethod
    def of(cls, text: str, input_: object, output: object) -> Reply:
        reply = cls(text)
        if type(input_) is int and type(output) is int:
            reply.input, reply.output = input_, output
        return reply


Ask = Callable[[str, dict], str]


class ClassifyError(Exception):
    pass


class BadReply(ClassifyError):
    """The AI answered, but not in the form asked for."""


def connect(config: AIConfig, key: str | None = None) -> Ask:
    """The chosen way to ask. Without a key, the saved one is used. Nothing is sent yet."""
    name = config.backend
    if name == "auto":
        name = "claude-code" if find_claude() else "api"
    if name == "claude-code":
        return lambda prompt, schema: ask_claude_code(prompt, config.model or CLAUDE_MODEL)
    if name == "codex":
        return lambda prompt, schema: ask_codex(prompt, schema, config.model)
    if name == "ollama":
        return lambda prompt, schema: ask_ollama(prompt, schema, config.model, config.base_url or OLLAMA_URL)
    if name == "endpoint":
        return Endpoint(config.base_url, config.model, key or ai_key(config.base_url))
    key = key or os.environ.get("ANTHROPIC_API_KEY") or ai_key(ANTHROPIC_URL)
    if not key:
        raise ClassifyError("No AI is set up yet. Choose one in the control panel, or with: email-sorter ai")
    return lambda prompt, schema: ask_claude_api(prompt, schema, config.model or CLAUDE_MODEL, key)


# --- command lines that use a subscription -----------------------------------------------------


def _find(name: str, *places: Path) -> str | None:
    """A program on the PATH, or where its installer puts it: a new PATH only counts after signing in again."""
    if os.environ.get("APPDATA"):
        places += (Path(os.environ["APPDATA"]) / "npm" / f"{name}.cmd",)
    return shutil.which(name) or next((str(p) for p in places if p.exists()), None)


def find_claude() -> str | None:
    return _find("claude", Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude"))


def find_codex() -> str | None:
    local = os.environ.get("LOCALAPPDATA")
    places = [Path(local) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"] if local else []
    return _find("codex", *places)


def _run(name: str, command: list[str], prompt: str, folder: str, without: tuple[str, ...]):
    """Run in an empty folder. `without` names keys that would bill an API instead of using the plan."""
    env = {k: v for k, v in os.environ.items() if k not in (*without, PASSWORD_ENV, KEY_ENV)}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        return subprocess.run(
            command, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=folder, env=env, timeout=TIMEOUT, creationflags=flags,
        )  # fmt: skip
    except subprocess.TimeoutExpired as e:
        raise ClassifyError(f"{name} took more than {TIMEOUT // 60} minutes to answer") from e


def _claude_tokens(usage) -> tuple[int, int]:
    usage = usage if isinstance(usage, dict) else {}
    parts = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    return sum(usage.get(p) or 0 for p in parts), usage.get("output_tokens") or 0


def ask_claude_code(prompt: str, model: str) -> str:
    """One question to the Claude Code command line, on the user's Claude plan.

    It gets no tools, no settings or CLAUDE.md files, and our one line in place of its instructions for coding.
    """
    program = find_claude()
    if not program:
        raise ClassifyError("Claude Code is not installed. See https://code.claude.com/docs/en/setup")
    command = [
        program, "-p", "--output-format", "json", "--model", model, "--effort", "low",
        "--system-prompt", SYSTEM, "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
    ]  # fmt: skip
    with tempfile.TemporaryDirectory() as empty:
        done = _run("Claude Code", command, prompt, empty, ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"))
    try:
        reply = json.loads(done.stdout)
    except ValueError as e:
        raise ClassifyError(f"Claude Code failed: {(done.stderr or done.stdout).strip()[:300]}") from e
    if reply.get("is_error") or "result" not in reply:
        raise ClassifyError(f"Claude Code failed: {str(reply.get('result'))[:300]}")
    return Reply.of(reply["result"], *_claude_tokens(reply.get("usage")))


# Codex has no single switch for "no tools". Without these it cannot run commands, read files or go online.
# An unknown name makes Codex stop with an error, so a version that renames one never runs with it left on.
CODEX_OFF = (
    "shell_tool", "unified_exec", "view_image", "apps", "plugins", "hooks", "browser_use", "computer_use",
    "image_generation", "multi_agent",
)  # fmt: skip


def ask_codex(prompt: str, schema: dict, model: str) -> str:
    """One question to the Codex command line, on the user's ChatGPT plan."""
    program = find_codex()
    if not program:
        raise ClassifyError("Codex is not installed. See https://developers.openai.com/codex/cli/")
    with tempfile.TemporaryDirectory() as folder:
        empty, rules, answer = Path(folder, "empty"), Path(folder, "schema.json"), Path(folder, "answer.txt")
        empty.mkdir()
        rules.write_text(json.dumps(schema), encoding="utf-8")
        command = [
            program, "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
            "--sandbox", "read-only", "--web-search", "disabled", "--effort", "low", "--color", "never",
            "--output-schema", str(rules), "--output-last-message", str(answer),
        ]  # fmt: skip
        for feature in CODEX_OFF:
            command += ["--disable", feature]
        if model:
            command += ["--model", model]
        done = _run("Codex", [*command, "-"], prompt, str(empty), ("OPENAI_API_KEY", "CODEX_API_KEY"))
        if done.returncode or not answer.exists():
            raise ClassifyError(
                f"Codex failed: {(done.stderr or done.stdout).strip()[-300:]}\n"
                "If it is not signed in, run: codex login. If it names an unknown flag or option, update Codex."
            )
        return answer.read_text(encoding="utf-8")


# --- over the network --------------------------------------------------------------------------


class _Refused(ClassifyError):
    """The server did not accept the request itself."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # following one could carry the key and the emails to another server


def request_json(url: str, body: dict | None = None, key: str | None = None, timeout: int = TIMEOUT) -> dict:
    headers = {"Content-Type": "application/json", "User-Agent": "email-sorter"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = None if body is None else json.dumps(body).encode()
    handlers = [_NoRedirects] + ([urllib.request.ProxyHandler({})] if is_local(url) else [])
    try:
        request = urllib.request.Request(url, data, headers)
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
            reply = json.load(response)
    except urllib.error.HTTPError as e:
        detail = e.read(2000).decode("utf-8", "replace").strip()
        if key:
            detail = detail.replace(key, "(key)")
        if e.code in (401, 403):
            raise ClassifyError(f"{url} refused the API key ({e.code}): {detail[:300]}") from e
        kind = _Refused if e.code in (400, 422) else ClassifyError
        raise kind(f"{url} answered {e.code}: {detail[:300]}") from e
    except TimeoutError as e:
        raise ClassifyError(f"{url} took too long to answer. A smaller batch_size or model may help") from e
    except OSError as e:
        hint = ". Is the program running?" if is_local(url) else ""
        raise ClassifyError(f"Could not reach {url}: {getattr(e, 'reason', e)}{hint}") from e
    except ValueError as e:  # covers broken JSON, and a key with characters a header cannot hold
        raise ClassifyError(f"{url} did not answer with JSON. Check the address and the key") from e
    if not isinstance(reply, dict):
        raise ClassifyError(f"{url} did not answer in the expected form")
    return reply


class Endpoint:
    """Any server that speaks OpenAI's chat completions: most AI companies, and most programs for local models."""

    def __init__(self, base_url: str, model: str, key: str | None):
        self.url, self.model, self.key = f"{base_url}/chat/completions", model, key
        self.schema_works = True

    def __call__(self, prompt: str, schema: dict) -> str:
        body = {"model": self.model, "messages": [{"role": "user", "content": prompt}]}
        if self.schema_works:
            format_ = {"type": "json_schema", "json_schema": {"name": "sorting", "strict": True, "schema": schema}}
            try:
                return self._send({**body, "response_format": format_})
            except _Refused:
                # Not every server can enforce a schema. The prompt asks for the same form, and answers are checked.
                reply = self._send(body)
                self.schema_works = False
                return reply
        return self._send(body)

    def _send(self, body: dict) -> str:
        reply = request_json(self.url, body, self.key)
        try:
            text = reply["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise ClassifyError(f"{self.url} did not answer in the expected form: {str(reply)[:300]}") from e
        if not isinstance(text, str):
            raise BadReply("The AI gave an empty answer")
        usage = reply.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        return Reply.of(text, usage.get("prompt_tokens"), usage.get("completion_tokens"))


def ask_ollama(prompt: str, schema: dict, model: str, base_url: str) -> str:
    """Ollama's own API rather than its OpenAI one, because only this one can make room for the whole prompt.

    Its usual room is 4096 tokens on most PCs, and it cuts off what does not fit without saying so.
    """
    needed = len(prompt.encode()) // 3 + 4096  # a token is rarely under 3 bytes; the rest is for the answer
    room = -(-needed // 8192) * 8192  # in steps, because every change makes Ollama load the model again
    reply = request_json(
        f"{base_url}/api/chat",
        {
            "model": model, "messages": [{"role": "user", "content": prompt}], "stream": False,
            "format": schema, "options": {"num_ctx": room},
        },
    )  # fmt: skip
    message = reply.get("message")
    text = message.get("content") if isinstance(message, dict) else None
    if not text:
        raise BadReply("The AI gave an empty answer")
    return Reply.of(text, reply.get("prompt_eval_count"), reply.get("eval_count"))


def list_models(backend: str, base_url: str, key: str | None) -> list[str]:
    """Names the server offers, or nothing if it does not say."""
    path, items, name = ("/api/tags", "models", "name") if backend == "ollama" else ("/models", "data", "id")
    try:
        return sorted(str(m[name]) for m in request_json(base_url + path, key=key, timeout=15)[items])
    except (ClassifyError, KeyError, TypeError):
        return []


def ask_claude_api(prompt: str, schema: dict, model: str, key: str) -> str:
    try:
        import anthropic
    except ImportError as e:
        raise ClassifyError('The Claude API needs one more package: pip install -e ".[api]"') from e
    # Another Claude model answers if this one declines. Haiku does not offer that.
    fallback = {} if "haiku" in model else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    try:
        response = anthropic.Anthropic(api_key=key).beta.messages.create(
            model=model,
            max_tokens=16000,
            system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": prompt}],
            **fallback,
        )
    except anthropic.AuthenticationError as e:
        raise ClassifyError("The Claude API refused the key") from e
    except anthropic.APIStatusError as e:
        raise ClassifyError(f"The Claude API answered {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise ClassifyError("Could not reach the Claude API") from e
    if response.stop_reason != "end_turn":
        raise ClassifyError(f"The Claude API stopped early: {response.stop_reason}")
    text = next(block.text for block in reversed(response.content) if block.type == "text")
    return Reply.of(text, *_claude_tokens(response.usage.model_dump()))

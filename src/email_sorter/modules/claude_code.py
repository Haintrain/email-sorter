"""Claude through the Claude Code command line, on the user's Claude plan."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from ..contract import AI_GETS, AIError, AISettings, Ask, Module, Preset, Reply
from ._claude import MODEL, SYSTEM, tokens
from ._program import find_program, problem, run

MODULE = Module(
    name="claude-code",
    kind="ai",
    title="Claude, on your Claude plan",
    gets=AI_GETS,
    goes_to="Anthropic, through the Claude Code program on this computer",
    presets=(Preset(1, "Claude, on your Claude plan", "Needs the Claude Code program. No separate bill."),),
    uses=frozenset({"model"}),
    default_model=MODEL,
    guide="https://code.claude.com/docs/en/setup",
    auto=1,
)


def find() -> str | None:
    return find_program("claude", Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude"))


def sign_in() -> list[str]:
    return ["auth", "login"]


def connect(settings: AISettings) -> Ask:
    return lambda prompt, schema: ask(prompt, settings.model or MODEL)


def ask(prompt: str, model: str) -> str:
    """One question to the Claude Code command line, on the user's Claude plan.

    It gets no tools, no settings or CLAUDE.md files, and our one line in place of its instructions for coding.
    """
    program = find()
    if not program:
        raise AIError("Claude Code is not installed. See https://code.claude.com/docs/en/setup")
    command = [
        program, "-p", "--output-format", "json", "--model", model, "--effort", "low",
        "--system-prompt", SYSTEM, "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
    ]  # fmt: skip
    with tempfile.TemporaryDirectory() as empty:
        done = run("Claude Code", command, prompt, empty, own=("CLAUDE_CODE_OAUTH_TOKEN",))
    try:
        reply = json.loads(done.stdout)
    except ValueError as e:
        said = (done.stderr or done.stdout).strip()
        raise problem(f"Claude Code failed: {said[:300]}", said) from e
    if reply.get("is_error") or "result" not in reply:
        said = str(reply.get("result"))
        raise problem(f"Claude Code failed: {said[:300]}", said)
    return Reply.of(reply["result"], *tokens(reply.get("usage")))

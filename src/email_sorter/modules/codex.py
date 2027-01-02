"""ChatGPT through the Codex command line, on the user's ChatGPT plan."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from ..contract import AI_GETS, AIError, AISettings, Ask, Module, Preset
from ._program import find_program, problem, run

MODULE = Module(
    name="codex",
    kind="ai",
    title="ChatGPT, on your ChatGPT plan",
    gets=AI_GETS,
    goes_to="OpenAI, through the Codex program on this computer",
    presets=(Preset(2, "ChatGPT, on your ChatGPT plan", "Needs the Codex program. No separate bill."),),
    uses=frozenset({"model"}),
    guide="https://developers.openai.com/codex/cli/",
)


def find() -> str | None:
    local = os.environ.get("LOCALAPPDATA")
    places = [Path(local) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"] if local else []
    return find_program("codex", *places)


def sign_in() -> list[str]:
    return ["login"]


def connect(settings: AISettings) -> Ask:
    return lambda prompt, schema: ask(prompt, schema, settings.model)


# Codex has no single switch for "no tools". Without these it cannot run commands, read files or go online.
# An unknown name makes Codex stop with an error, so a version that renames one never runs with it left on.
CODEX_OFF = (
    "shell_tool", "unified_exec", "view_image", "apps", "plugins", "hooks", "browser_use", "computer_use",
    "image_generation", "multi_agent",
)  # fmt: skip


def ask(prompt: str, schema: dict, model: str) -> str:
    """One question to the Codex command line, on the user's ChatGPT plan."""
    program = find()
    if not program:
        raise AIError("Codex is not installed. See https://developers.openai.com/codex/cli/")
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
        done = run("Codex", [*command, "-"], prompt, str(empty))
        if done.returncode or not answer.exists():
            said = (done.stderr or done.stdout).strip()[-300:]
            raise problem(
                f"Codex failed: {said}\n"
                "If it is not signed in, run: codex login. If it names an unknown flag or option, update Codex.",
                said,
            )
        return answer.read_text(encoding="utf-8")

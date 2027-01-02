"""Claude through its API, with a key that Anthropic bills."""

from __future__ import annotations

from ..contract import AI_GETS, AIError, AIRefused, AISettings, Ask, Module, Preset, Reply
from ._claude import MODEL, SYSTEM, tokens
from ._http import retry_after

MODULE = Module(
    name="api",
    kind="ai",
    title="Claude, with an API key",
    gets=AI_GETS,
    goes_to="Anthropic",
    presets=(Preset(4, "Claude, with an API key", "Billed by Anthropic for what you use."),),
    uses=frozenset({"key", "model"}),
    default_model=MODEL,
    key_server="https://api.anthropic.com",
    key_env="ANTHROPIC_API_KEY",
    auto=2,
)


def connect(settings: AISettings) -> Ask:
    if not settings.key:
        raise AIError("No AI is set up yet. Choose one in the control panel, or with: email-sorter ai")
    return lambda prompt, schema: ask(prompt, schema, settings.model or MODEL, settings.key)


def ask(prompt: str, schema: dict, model: str, key: str) -> str:
    try:
        import anthropic
    except ImportError as e:
        raise AIError('The Claude API needs one more package: pip install -e ".[api]"') from e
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
        raise AIRefused("The Claude API refused the key") from e
    except anthropic.APIStatusError as e:
        text = f"The Claude API answered {e.status_code}: {e.message}"
        if e.status_code == 429:
            raise AIRefused(text, retry_after(e.response.headers)) from e
        raise (AIRefused if e.status_code == 403 else AIError)(text) from e
    except anthropic.APIConnectionError as e:
        raise AIError("Could not reach the Claude API") from e
    if response.stop_reason != "end_turn":
        raise AIError(f"The Claude API stopped early: {response.stop_reason}")
    text = next(block.text for block in reversed(response.content) if block.type == "text")
    return Reply.of(text, *tokens(response.usage.model_dump()))

"""A model on this computer or the home network, through Ollama."""

from __future__ import annotations

from ..contract import AI_GETS, AISettings, Ask, BadReply, Module, Preset, Reply
from ._http import model_names, request_json

URL = "http://localhost:11434"
MODULE = Module(
    name="ollama",
    kind="ai",
    title="A model in Ollama",
    gets=AI_GETS,
    goes_to="Ollama on this computer, or at the address you fill in",
    presets=(Preset(5, "A model on this computer, with Ollama", "Free, and your mail stays here. Sorts less reliably.", URL),),
    uses=frozenset({"url", "model"}),
    requires=frozenset({"model"}),
    default_url=URL,
)


def connect(settings: AISettings) -> Ask:
    return lambda prompt, schema: ask(prompt, schema, settings.model, settings.url)


def models(url: str, key: str | None) -> list[str]:
    return model_names(f"{url}/api/tags", "models", "name")


def ask(prompt: str, schema: dict, model: str, base_url: str) -> str:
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

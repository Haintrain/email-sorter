"""Any server that speaks OpenAI's chat completions, online or on this computer."""

from __future__ import annotations

from ..contract import AI_GETS, AIError, AISettings, Ask, BadReply, Module, Preset, Reply
from ._http import NotAccepted, model_names, request_json

MODULE = Module(
    name="endpoint",
    kind="ai",
    title="A service or local server with an OpenAI-compatible address",
    gets=AI_GETS,
    goes_to="the server at the address you fill in",
    presets=(
        Preset(3, "Another service, with an API key", "OpenAI, Gemini, OpenRouter or any service with an OpenAI-compatible address."),
        Preset(6, "A model on this computer, with LM Studio or similar", "Turn on the app's local server first.", "http://localhost:1234/v1"),
    ),
    uses=frozenset({"url", "key", "model"}),
    requires=frozenset({"url", "model"}),
)


def connect(settings: AISettings) -> Ask:
    return Endpoint(settings.url, settings.model, settings.key)


def models(url: str, key: str | None) -> list[str]:
    return model_names(f"{url}/models", "data", "id", key)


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
            except NotAccepted:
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
            raise AIError(f"{self.url} did not answer in the expected form: {str(reply)[:300]}") from e
        if not isinstance(text, str):
            raise BadReply("The AI gave an empty answer")
        usage = reply.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        return Reply.of(text, usage.get("prompt_tokens"), usage.get("completion_tokens"))

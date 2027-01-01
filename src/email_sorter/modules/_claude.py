"""What the two ways to reach Claude have in common."""

from __future__ import annotations

MODEL = "claude-sonnet-5-6"  # sorting is a light job, so not the largest model
SYSTEM = "You sort email. Answer with only the JSON the user asks for."


def tokens(usage: object) -> tuple[int, int]:
    usage = usage if isinstance(usage, dict) else {}
    parts = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    return sum(usage.get(p) or 0 for p in parts), usage.get("output_tokens") or 0

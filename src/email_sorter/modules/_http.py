"""Questions to an AI server over the network, for the modules that need them."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime

from ..contract import AIError, AIRefused, is_local

TIMEOUT = 600  # seconds for one batch; a local model on a PC without a graphics card is slow


class NotAccepted(AIError):
    """The server did not accept the request itself."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # following one could carry the key and the emails to another server


def retry_after(headers) -> float | None:
    """When the server said to come back, as a Unix time. The header holds seconds or a date."""
    value = (headers.get("Retry-After") or "").strip()
    try:
        return time.time() + int(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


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
            raise AIRefused(f"{url} refused the API key ({e.code}): {detail[:300]}") from e
        if e.code == 429:
            raise AIRefused(f"{url} says there were too many requests (429): {detail[:300]}", retry_after(e.headers)) from e
        kind = NotAccepted if e.code in (400, 422) else AIError
        raise kind(f"{url} answered {e.code}: {detail[:300]}") from e
    except TimeoutError as e:
        raise AIError(f"{url} took too long to answer. A smaller batch_size or model may help") from e
    except OSError as e:
        hint = ". Is the program running?" if is_local(url) else ""
        raise AIError(f"Could not reach {url}: {getattr(e, 'reason', e)}{hint}") from e
    except ValueError as e:  # covers broken JSON, and a key with characters a header cannot hold
        raise AIError(f"{url} did not answer with JSON. Check the address and the key") from e
    if not isinstance(reply, dict):
        raise AIError(f"{url} did not answer in the expected form")
    return reply


def model_names(url: str, items: str, name: str, key: str | None = None) -> list[str]:
    """Names the server offers, or nothing if it does not say."""
    try:
        return sorted(str(m[name]) for m in request_json(url, key=key, timeout=15)[items])
    except (AIError, KeyError, TypeError):
        return []

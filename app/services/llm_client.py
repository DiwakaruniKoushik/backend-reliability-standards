# app/services/llm_client.py

"""
Anthropic LLM Client (singleton)

Thin async wrapper around the Anthropic Messages API. Anthropic-only -- no
OpenAI branch, no provider fallback (house policy: Sonnet exclusively).

Model is env-selectable via LLM_MODEL (see config.py); the key via
ANTHROPIC_API_KEY. Two callers: the netlist parser's subcircuit->family
classifier (text-only, via complete_json) and the effects/safety-measures
image extraction route (via complete_json_with_image) -- deterministic
families never reach either.

Singleton: one module-level AsyncAnthropic client, created lazily on first
use, max_retries=0 (we surface failures, never silently retry), bounded
timeout so a hung request can't wedge a parse.
"""

import json
import logging
from typing import Any, Optional

from anthropic import AsyncAnthropic

from app.config import settings

logger = logging.getLogger(__name__)

# Bounded timeout -- a hung classify call must fail loud, not hang the parse.
_TIMEOUT_SECONDS = 90.0

# Module-level singleton. Lazy so importing this module never forces a client
# (and never crashes) when no key is configured -- the key check happens at
# call time with a clear, catchable error.
_client: Optional[AsyncAnthropic] = None


class LLMNotConfiguredError(RuntimeError):
    """Raised when an LLM call is attempted without ANTHROPIC_API_KEY set."""


class LLMResponseError(RuntimeError):
    """Raised when a model response is unusable (truncated / empty / non-JSON)."""


def _get_client() -> AsyncAnthropic:
    """Return the module-level AsyncAnthropic singleton, creating it once.

    Fail-loud: no key -> LLMNotConfiguredError, so the caller can turn it into a
    clean message instead of a 500 from deep in the SDK.
    """
    global _client
    if not settings.ANTHROPIC_API_KEY:
        raise LLMNotConfiguredError(
            "ANTHROPIC_API_KEY is not set. Netlist subcircuit classification "
            "requires an Anthropic API key in the backend environment."
        )
    if _client is None:
        _client = AsyncAnthropic(
            api_key=settings.ANTHROPIC_API_KEY,
            max_retries=0,  # surface failures; do not silently retry
            timeout=_TIMEOUT_SECONDS,
        )
        logger.info(
            "AsyncAnthropic client initialized (model=%s)", settings.LLM_MODEL
        )
    return _client


async def complete(
    prompt: str,
    *,
    system: Optional[str] = None,
    max_tokens: int = 1024,
) -> str:
    """Single-turn completion. Returns the concatenated text of the response.

    Fail-loud on truncation: stop_reason == "max_tokens" means the body is
    incomplete -- raise rather than hand back a truncated (and likely
    unparseable) blob.
    """
    client = _get_client()

    kwargs: dict[str, Any] = {
        "model": settings.LLM_MODEL,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system

    try:
        message = await client.messages.create(**kwargs)
    except Exception as e:
        logger.error("Anthropic completion failed: %s", e)
        raise

    if message.stop_reason == "max_tokens":
        raise LLMResponseError(
            "LLM response was truncated (hit max_tokens). "
            "Increase max_tokens or reduce the request."
        )

    text = "".join(
        block.text
        for block in message.content
        if getattr(block, "type", None) == "text"
    ).strip()

    if not text:
        raise LLMResponseError("LLM returned an empty response.")

    return text


def _parse_json_response(raw: str) -> Any:
    """Strip markdown fences and json.loads the result.

    Same fence-stripping the FMEDA adapter uses (Claude sometimes wraps JSON in
```json ... ```). Pulled out of complete_json so complete_json_with_image can
    share it byte-for-byte instead of a second copy silently drifting from the
    first. Raises LLMResponseError on unparseable output -- never returns a
    half-parsed structure.
    """
    cleaned = raw.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as e:
        logger.error("LLM returned non-JSON output: %s | raw=%r", e, raw[:500])
        raise LLMResponseError(f"LLM returned invalid JSON: {e}") from e


async def complete_json(
    prompt: str,
    *,
    system: Optional[str] = None,
    max_tokens: int = 1024,
) -> Any:
    """complete() + strip markdown fences + json.loads.

    Raises LLMResponseError on unparseable output -- never returns a
    half-parsed structure.
    """
    raw = await complete(prompt, system=system, max_tokens=max_tokens)
    return _parse_json_response(raw)


async def complete_json_with_image(
    prompt: str,
    *,
    image_base64: str,
    media_type: str,
    system: Optional[str] = None,
    max_tokens: int = 1024,
) -> Any:
    """Like complete_json, but the request actually carries an image.

    A string `content` is TEXT to the Messages API no matter what it
    contains -- concatenating base64 characters onto a prompt does not
    smuggle pixels into it; Claude just reads a very long, meaningless word.
    An image only reaches the model as its own {"type": "image", "source":
    {...}} content block, sent ALONGSIDE a {"type": "text", ...} block, which
    is the one structural difference from complete(): messages.create() takes
    a list of content blocks here instead of a bare string.

    Deliberately does NOT call complete() -- complete() is what
    netlist_parser.py depends on unchanged, and giving it a content list
    instead of a string prompt would be exactly the signature/behaviour
    change this function exists to avoid. _get_client() and settings.LLM_MODEL
    are still the same singleton and model complete() uses; only the request
    shape and this docstring differ. _parse_json_response is the same
    function complete_json calls, so both paths agree on what "parseable"
    means.
    """
    client = _get_client()

    kwargs: dict[str, Any] = {
        "model": settings.LLM_MODEL,
        "max_tokens": max_tokens,
        "messages": [{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": image_base64,
                    },
                },
                {"type": "text", "text": prompt},
            ],
        }],
    }
    if system:
        kwargs["system"] = system

    try:
        message = await client.messages.create(**kwargs)
    except Exception as e:
        logger.error("Anthropic image completion failed: %s", e)
        raise

    if message.stop_reason == "max_tokens":
        raise LLMResponseError(
            "LLM response was truncated (hit max_tokens). "
            "Increase max_tokens or reduce the request."
        )

    text = "".join(
        block.text
        for block in message.content
        if getattr(block, "type", None) == "text"
    ).strip()

    if not text:
        raise LLMResponseError("LLM returned an empty response.")

    return _parse_json_response(text)
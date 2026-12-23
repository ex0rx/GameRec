"""Hosted chat for GameRec explanations using Groq's strict JSON output."""

import asyncio
import math
import re
import time
from dataclasses import dataclass

import httpx

from gamerec.core.config import settings
from gamerec.integrations.ollama import (
    OllamaResponseError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)

_ACCOUNT_ID = re.compile(r"(?<![0-9])[0-9]{17}(?![0-9])")


class ExplanationCapacityError(OllamaUnavailableError):
    def __init__(self, retry_after: int):
        super().__init__("Hosted explanation capacity is temporarily unavailable")
        self.retry_after = retry_after


@dataclass
class _ProviderCapacity:
    """Both routes share this quota cooldown within the single API worker."""

    active: int = 0
    retry_at: float = 0.0

    def reserve(self) -> None:
        remaining = self.retry_at - time.monotonic()
        if remaining > 0:
            raise ExplanationCapacityError(math.ceil(remaining))
        if self.active >= settings.groq_max_concurrent_requests:
            raise ExplanationCapacityError(1)
        self.active += 1

    def observe_rate_limit(self, header: str) -> ExplanationCapacityError:
        seconds = int(header) if re.fullmatch(r"[0-9]{1,8}", header) else 60
        seconds = max(1, min(seconds, 86_400))
        self.retry_at = max(self.retry_at, time.monotonic() + seconds)
        return ExplanationCapacityError(seconds)


_capacity = _ProviderCapacity()


def create_groq_client() -> httpx.AsyncClient:
    api_key = settings.groq_api_key
    if not api_key:
        raise OllamaUnavailableError("Hosted explanation credentials are missing")
    timeout = settings.groq_timeout_seconds
    return httpx.AsyncClient(
        base_url="https://api.groq.com/openai/v1/",
        headers={"Authorization": f"Bearer {api_key.get_secret_value()}"},
        timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
        trust_env=False,
    )


async def chat_with_groq(
    client: httpx.AsyncClient,
    messages: list[dict[str, str]],
    response_schema: dict[str, object],
) -> str:
    """Send only the supplied prompt, and return validated assistant JSON text."""
    sanitized = [
        {
            "role": message["role"],
            "content": _ACCOUNT_ID.sub("[redacted]", message["content"]),
        }
        for message in messages
    ]
    if sum(len(message["content"].encode()) for message in sanitized) > 24_000:
        raise OllamaResponseError("Explanation context exceeds the hosted input limit")

    _capacity.reserve()
    try:
        async with asyncio.timeout(settings.groq_timeout_seconds):
            response = await client.post(
                "chat/completions",
                json={
                    "model": settings.groq_model,
                    "messages": sanitized,
                    "stream": False,
                    "reasoning_effort": "low",
                    "include_reasoning": False,
                    "max_completion_tokens": 768,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "gamerec_explanation",
                            "strict": True,
                            "schema": response_schema,
                        },
                    },
                },
            )
    except (httpx.TimeoutException, TimeoutError):
        raise OllamaTimeoutError("Hosted explanation request timed out") from None
    except httpx.RequestError:
        raise OllamaUnavailableError("Hosted explanation request failed") from None
    finally:
        _capacity.active -= 1

    if response.status_code == 429:
        raise _capacity.observe_rate_limit(response.headers.get("Retry-After", ""))
    if not response.is_success:
        raise OllamaUnavailableError("Hosted explanation provider returned an error")

    try:
        (choice,) = response.json()["choices"]
        message = choice["message"]
        content = message["content"]
        if (
            choice["finish_reason"] != "stop"
            or message["role"] != "assistant"
            or message.get("refusal")
            or not isinstance(content, str)
            or not content.strip()
        ):
            raise ValueError("Unusable hosted response")
    except (TypeError, ValueError, KeyError, AttributeError):
        raise OllamaResponseError("Hosted explanation output was invalid") from None
    return content

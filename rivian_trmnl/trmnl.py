"""Push merge_variables to a TRMNL private-plugin webhook."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from .payload import encode

log = logging.getLogger(__name__)

Post = Callable[[str, bytes], Awaitable[int]]  # (url, body) -> HTTP status


class PushResult(Enum):
    OK = "ok"
    RATE_LIMITED = "rate_limited"
    FAILED = "failed"


def redact_url(url: str) -> str:
    """Webhook URLs work like passwords: keep the host and path prefix, and only the last 4 characters
    of the final path segment. Trailing slashes and query strings are dropped, never echoed."""
    parts = urlsplit(url)
    segments = [s for s in parts.path.split("/") if s]
    if not segments:
        return f"{parts.scheme}://{parts.netloc}"
    prefix = "/".join(segments[:-1])
    return f"{parts.scheme}://{parts.netloc}/{prefix + '/' if prefix else ''}…{segments[-1][-4:]}"


async def push(
    url: str,
    merge_variables: dict[str, Any],
    *,
    post: Post,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    retry_delay: float = 60.0,
) -> PushResult:
    """POST once; retry once after `retry_delay` on a network error or 5xx. 429 and other 4xx are not retried."""
    body = encode(merge_variables)
    for attempt in (1, 2):
        try:
            status = await post(url, body)
        except Exception as ex:  # network-level failure
            log.warning("TRMNL push to %s failed: %s", redact_url(url), type(ex).__name__)
        else:
            if 200 <= status < 300:
                return PushResult.OK
            if status == 429:
                log.warning("TRMNL rate limit hit for %s; skipping until next cycle", redact_url(url))
                return PushResult.RATE_LIMITED
            log.warning("TRMNL push to %s returned HTTP %s", redact_url(url), status)
            if status < 500:
                return PushResult.FAILED
        if attempt == 1:
            await sleep(retry_delay)
    return PushResult.FAILED


def _rejection_reason(body: str, url: str) -> str:
    """TRMNL's explanation on one short line, with the webhook's secret id removed."""
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    text = str(data["message"]) if isinstance(data, dict) and data.get("message") else body
    secret = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
    if secret:
        text = text.replace(secret, "…")
    return " ".join(text.split())[:300]


def aiohttp_post(session: aiohttp.ClientSession) -> Post:
    async def post(url: str, body: bytes) -> int:
        async with session.post(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            timeout=aiohttp.ClientTimeout(total=20),
        ) as response:
            if 400 <= response.status < 500:
                # TRMNL explains rejections in the body. It is untrusted text, so clean it before logging.
                reason = _rejection_reason(await response.text(errors="replace"), url)
                if reason:
                    log.warning("TRMNL said: %s", reason)
            return response.status

    return post

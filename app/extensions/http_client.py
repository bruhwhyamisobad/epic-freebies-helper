# -*- coding: utf-8 -*-
"""Shared async HTTP client for pooled outbound LLM requests."""

from __future__ import annotations

import httpx

_client: httpx.AsyncClient | None = None


async def get_async_client() -> httpx.AsyncClient:
    """Return the process-wide client, creating it lazily when needed."""
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(120.0, connect=30.0),
            limits=httpx.Limits(max_connections=30, max_keepalive_connections=10),
        )
    return _client


async def close_async_client() -> None:
    """Close and clear the shared client; safe to call repeatedly at shutdown."""
    global _client
    client = _client
    _client = None
    if client is not None and not client.is_closed:
        await client.aclose()

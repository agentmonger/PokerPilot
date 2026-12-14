# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-key token buckets — the whole abuse boundary, in-memory.

A public instance is one bored script away from 10k fake sessions or an
LLM/Jira call flood. Each RateLimiter is keyed per caller (client IP on
HTTP, socket on WS): `rate` tokens refill per minute up to `burst`.

rate <= 0 disables limiting — tests and local dev can opt out via env.
Knobs read lazily (main.py loads .env AFTER imports; live edits work).
"""
from __future__ import annotations

import os
import threading
import time

_MAX_KEYS = 10_000  # distinct-key spray can't grow the map past this
_STALE_SEC = 3600   # idle keys swept once the map is at capacity


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


class RateLimiter:
    """Token bucket per key.

    rate_env/burst_env name the env vars (tokens per MINUTE / bucket
    size); the defaults apply when they're unset. Lazy reads mean a
    monkeypatched or edited env takes effect on the next call."""

    def __init__(
        self,
        rate_env: str,
        burst_env: str,
        rate_per_min: float,
        burst: float,
    ) -> None:
        self._rate_env = rate_env
        self._burst_env = burst_env
        self._rate_default = rate_per_min
        self._burst_default = burst
        self._buckets: dict = {}  # key -> [tokens, last_touch]
        self._lock = threading.Lock()

    def allow(self, key) -> bool:
        rate = _env_float(self._rate_env, self._rate_default) / 60.0
        burst = _env_float(self._burst_env, self._burst_default)
        if rate <= 0:
            return True  # disabled
        now = time.monotonic()
        with self._lock:
            entry = self._buckets.get(key)
            tokens = burst if entry is None else min(
                burst, entry[0] + (now - entry[1]) * rate
            )
            ok = tokens >= 1.0
            self._buckets[key] = [tokens - 1.0 if ok else tokens, now]
            if len(self._buckets) > _MAX_KEYS:
                self._buckets = {
                    k: v
                    for k, v in self._buckets.items()
                    if now - v[1] < _STALE_SEC
                }
            return ok

    def reset(self) -> None:
        """Drop every bucket — tests restore a clean slate."""
        with self._lock:
            self._buckets.clear()

    def drop(self, key) -> None:
        """Forget one key — e.g. a socket that disconnected; keeps the
        map from pinning dead socket objects for the room's lifetime."""
        with self._lock:
            self._buckets.pop(key, None)


def client_key(request) -> str:
    """Stable bucket key for an HTTP/WS client — forwarded headers are
    spoofable, so trust the socket's peer, falling back for test envs."""
    host = getattr(getattr(request, "client", None), "host", None)
    return host or "unknown"

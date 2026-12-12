"""In-process token-bucket rate limiter for the webhook endpoint (FR-4, AC-3).

State is per container (no external store). Wiring requirement: call `check_ip` first (needs no
body). Call `check_installation` ONLY after the HMAC signature is verified and the installation
id parsed; unverified bodies must never be parsed, so the installation key must not be derived
from them.
"""

import math
import time
from collections.abc import Callable, Collection

from fastapi import HTTPException, Request

MAX_BUCKETS = 10_000


class RateLimiter:
    def __init__(
        self,
        *,
        ip_limit: int = 60,
        installation_limit: int = 120,
        window_seconds: int = 60,
        trusted_proxies: Collection[str] = (),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ip_limit = ip_limit
        self._installation_limit = installation_limit
        self._window = window_seconds
        self._trusted = frozenset(trusted_proxies)
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, last refill time)

    def client_ip(self, request: Request) -> str:
        """Peer address; X-Forwarded-For is honoured only when the peer is a trusted proxy."""
        peer = request.client.host if request.client else "unknown"
        if peer not in self._trusted:
            return peer
        hops = [
            h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()
        ]
        for hop in reversed(hops):  # rightmost untrusted hop is the real client
            if hop not in self._trusted:
                return hop
        return peer

    async def check_ip(self, request: Request) -> None:
        self._hit(f"ip:{self.client_ip(request)}", self._ip_limit)

    async def check_installation(self, installation_id: int) -> None:
        self._hit(f"inst:{installation_id}", self._installation_limit)

    def _hit(self, key: str, limit: int) -> None:
        now = self._clock()
        rate = limit / self._window  # tokens per second; capacity is `limit`
        tokens, last = self._buckets.get(key, (float(limit), now))
        tokens = min(float(limit), tokens + (now - last) * rate)
        if tokens < 1:
            self._buckets[key] = (tokens, now)
            retry = max(math.ceil((1 - tokens) / rate), 1)
            raise HTTPException(
                status_code=429, detail="rate limit exceeded", headers={"Retry-After": str(retry)}
            )
        self._buckets[key] = (tokens - 1, now)
        if len(self._buckets) > MAX_BUCKETS:
            self._prune(now)

    def _prune(self, now: float) -> None:
        """Drop buckets that have refilled completely (equivalent to a fresh bucket)."""
        for key in list(self._buckets):
            limit = self._ip_limit if key.startswith("ip:") else self._installation_limit
            tokens, last = self._buckets[key]
            if tokens + (now - last) * limit / self._window >= limit:
                del self._buckets[key]

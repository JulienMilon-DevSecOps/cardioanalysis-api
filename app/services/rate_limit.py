"""Rate limiting of the public routes (``/v1/public/*``), per client address.

A sliding window kept in memory: enough for one API process, nothing to
install. Behind a reverse proxy, uvicorn (``--proxy-headers``) must trust the
proxy's address, and only it (``FORWARDED_ALLOW_IPS``, see the README):
without it, every visitor shares the proxy's address and its limit; trusting
more, a client chooses its address and escapes the limit.

Addresses are only kept for the length of the window and never logged.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable

# Above this many addresses, the expired ones are dropped
_PRUNE_ABOVE = 10_000


class RateLimiter:
    """At most ``limit`` calls per ``window`` seconds for each key."""

    def __init__(
        self,
        limit: int,
        window: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Set the limit; ``clock`` is replaced by the tests."""
        self.limit = limit
        self.window = window
        self._clock = clock
        self._calls: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> int | None:
        """Count a call; return ``None`` if allowed, else the seconds to wait."""
        now = self._clock()
        with self._lock:
            if len(self._calls) > _PRUNE_ABOVE:
                self._prune(now)
            calls = self._calls.setdefault(key, deque())
            while calls and calls[0] <= now - self.window:
                calls.popleft()
            if len(calls) >= self.limit:
                return max(1, math.ceil(calls[0] + self.window - now))
            calls.append(now)
            return None

    def _prune(self, now: float) -> None:
        for key in [
            k for k, calls in self._calls.items() if calls[-1] <= now - self.window
        ]:
            del self._calls[key]

    def reset(self) -> None:
        """Forget every call (tests)."""
        with self._lock:
            self._calls.clear()

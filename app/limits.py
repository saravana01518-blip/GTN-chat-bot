"""In-memory sliding-window limits, keyed by visitor IP.

Counts live in this process only: they reset when the server restarts, and each worker
process keeps its own. Behind a reverse proxy every visitor shares the proxy's IP, so
set TRUST_PROXY=1 there to read the X-Forwarded-For header instead.
"""
import math
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from . import config


class Limit:
    def __init__(self, count: int, seconds: int):
        self.count, self.seconds = count, seconds


class Limiter:
    def __init__(self, *limits: Limit):
        self.limits = [lim for lim in limits if lim.count > 0]
        self.window = max((lim.seconds for lim in self.limits), default=0)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Seconds until `key` may act again (0 = allowed now). Does not record anything."""
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return 0
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            wait = 0.0
            for lim in self.limits:
                recent = [t for t in hits if t > now - lim.seconds]
                if len(recent) >= lim.count:
                    wait = max(wait, recent[-lim.count] + lim.seconds - now)
            return math.ceil(wait)

    def record(self, key: str, now: float | None = None) -> None:
        with self._lock:
            self._hits[key].append(time.monotonic() if now is None else now)
            if len(self._hits) > 10_000:  # forget idle visitors so memory stays bounded
                cutoff = (time.monotonic() if now is None else now) - self.window
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
                    del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


questions = Limiter(
    Limit(config.QUESTIONS_PER_10_MIN, 600),
    Limit(config.QUESTIONS_PER_DAY, 86_400),
)
# Wrong admin passwords: 5 per 15 minutes per IP.
admin_failures = Limiter(Limit(5, 900))


def visitor_ip(request: Request) -> str:
    hops = int(config.TRUST_PROXY)
    if hops:
        # Each proxy appends the address it saw, so count from the right: entries further
        # left come from the visitor and could be faked to dodge the limits.
        parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if parts:
            return parts[-hops] if len(parts) >= hops else parts[0]
    return request.client.host if request.client else "unknown"


def _wait_text(seconds: int) -> str:
    if seconds >= 3600:
        return f"about {round(seconds / 3600)} hour(s)"
    if seconds >= 60:
        return f"about {math.ceil(seconds / 60)} minute(s)"
    return f"{seconds} seconds"


def too_many(seconds: int, what: str) -> HTTPException:
    return HTTPException(
        429,
        f"You've reached the limit for {what}. Please try again in {_wait_text(seconds)}.",
        headers={"Retry-After": str(seconds)},
    )

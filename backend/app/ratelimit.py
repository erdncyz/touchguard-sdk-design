"""Token-bucket rate limiting, per installation and per IP.

Deliberately in-process and deliberately simple. Two honest limitations, stated here rather than
discovered in production:

* **Per process.** With N workers the effective limit is N× the configured one. For a single
  container it is exact; for a fleet, put the same buckets in Redis behind the `RateLimiter`
  interface — the call sites do not change.
* **Not a DoS defence.** It bounds one installation's write volume and one IP's, which is what
  keeps a runaway retry loop or a single scripted client from filling the table. Volumetric attacks
  belong upstream, at the load balancer.

Both dimensions are checked because they fail differently: a per-installation limit alone lets one
host mint fresh UUIDs forever, and a per-IP limit alone lets a botnet through one installation at a
time.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass
class _Bucket:
    tokens: float
    updated_at: float


@dataclass
class RateLimitDecision:
    allowed: bool
    #: Seconds until the next token, for `Retry-After`. Rounded up: a client that retries at
    #: exactly the boundary should not be refused again.
    retry_after: int = 0
    scope: str = ""


@dataclass
class RateLimiter:
    """A classic token bucket: `per_minute` tokens refilled continuously, `burst` in reserve."""

    per_minute: int
    burst: int
    _buckets: dict[str, _Bucket] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def check(self, key: str, now: float) -> RateLimitDecision:
        if self.per_minute <= 0:
            return RateLimitDecision(allowed=True)
        rate = self.per_minute / 60.0
        capacity = float(self.per_minute + self.burst)

        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(tokens=capacity, updated_at=now)
                self._buckets[key] = bucket
            elapsed = max(0.0, now - bucket.updated_at)
            bucket.tokens = min(capacity, bucket.tokens + elapsed * rate)
            bucket.updated_at = now

            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return RateLimitDecision(allowed=True)

            missing = 1.0 - bucket.tokens
            return RateLimitDecision(allowed=False, retry_after=max(1, int(missing / rate) + 1))

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def evict_full(self, now: float) -> int:
        """Drop buckets that have refilled completely — they are indistinguishable from absent.

        Without this the dictionary grows with every distinct installation id ever seen, which is
        a slow memory leak an attacker can drive by minting UUIDs.
        """
        rate = self.per_minute / 60.0
        capacity = float(self.per_minute + self.burst)
        with self._lock:
            stale = [
                key
                for key, bucket in self._buckets.items()
                if bucket.tokens + (now - bucket.updated_at) * rate >= capacity
            ]
            for key in stale:
                del self._buckets[key]
            return len(stale)

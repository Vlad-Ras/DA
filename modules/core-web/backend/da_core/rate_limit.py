"""Small bounded admission limiter for A's single ASGI process.

No network identity headers, user tokens or business payloads are retained.
The global bucket protects D/DB before authentication; actor buckets are
keyed only by an authenticated UUID returned by D, independent of NAT.
"""

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from math import ceil
from time import monotonic
from uuid import UUID

from da_core.errors import ApiFailure


class RateLimitExceeded(ApiFailure):
    def __init__(self, retry_after: int) -> None:
        super().__init__(429, "RATE_LIMITED", "Слишком много запросов. Повторите позже.")
        self.retry_after = retry_after


@dataclass
class Bucket:
    rate: float
    capacity: int
    tokens: float
    updated_at: float

    def consume(self, now: float) -> int | None:
        self.tokens = min(self.capacity, self.tokens + max(0.0, now - self.updated_at) * self.rate)
        self.updated_at = now
        if self.tokens >= 1:
            self.tokens -= 1
            return None
        return max(1, ceil((1 - self.tokens) / self.rate))


class RequestLimiter:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = monotonic,
        global_rate: float = 30,
        global_burst: int = 100,
        actor_rate: float = 8,
        actor_burst: int = 24,
        max_actors: int = 1024,
    ) -> None:
        if min(global_rate, global_burst, actor_rate, actor_burst, max_actors) <= 0:
            raise ValueError("Rate limiting requires positive limits")
        self.clock = clock
        self.global_bucket = Bucket(global_rate, global_burst, global_burst, clock())
        self.actor_rate = actor_rate
        self.actor_burst = actor_burst
        self.max_actors = max_actors
        self.actors: OrderedDict[UUID, Bucket] = OrderedDict()

    @property
    def actor_count(self) -> int:
        return len(self.actors)

    def global_request(self) -> int | None:
        # Synchronous check/update: no interleaving in the single ASGI event loop.
        return self.global_bucket.consume(self.clock())

    def actor_request(self, user_id: UUID) -> int | None:
        now = self.clock()
        bucket = self.actors.get(user_id)
        if bucket is None:
            if len(self.actors) >= self.max_actors:
                self.actors.popitem(last=False)
            bucket = Bucket(self.actor_rate, self.actor_burst, self.actor_burst, now)
            self.actors[user_id] = bucket
        else:
            self.actors.move_to_end(user_id)
        return bucket.consume(now)


def is_public_a_path(path: str) -> bool:
    # B/D, service-to-service routes, health, static assets and unknown paths
    # are not charged against A's public business quota.
    return any(
        path == prefix or path.startswith(prefix + "/")
        for prefix in (
            "/api/v1/orders",
            "/api/v1/workflows",
            "/api/v1/partner-tasks",
            "/api/v1/inquiries",
            "/api/v1/me",
        )
    )

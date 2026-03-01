import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True)
class RateLimitConfig:
    window_seconds: int
    max_requests: int


class InMemoryRateLimiter:
    def __init__(self, config: RateLimitConfig) -> None:
        self.config = config
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        cutoff = now - self.config.window_seconds

        with self._lock:
            q = self._hits[key]
            while q and q[0] <= cutoff:
                q.popleft()

            if len(q) >= self.config.max_requests:
                return False

            q.append(now)
            return True


def load_admin_rate_limit_config() -> RateLimitConfig:
    window = int(os.getenv("ADMIN_RATE_LIMIT_WINDOW_SECONDS", "60"))
    max_requests = int(os.getenv("ADMIN_RATE_LIMIT_MAX_REQUESTS", "20"))
    return RateLimitConfig(window_seconds=window, max_requests=max_requests)

import time


class InMemoryRateLimiter:
    """Small fixed-window in-memory rate limiter."""

    def __init__(self, *, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._buckets: dict[str, tuple[float, int]] = {}

    def check(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        window_start, count = self._buckets.get(key, (now, 0))
        if now - window_start >= self.window_seconds:
            window_start, count = now, 0
        if count >= self.limit:
            retry_after = max(1, int(self.window_seconds - (now - window_start)) + 1)
            self._buckets[key] = (window_start, count)
            return False, retry_after
        self._buckets[key] = (window_start, count + 1)
        return True, 0

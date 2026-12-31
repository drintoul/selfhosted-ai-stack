import time
from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
    """A deterministic per-run execution budget was exceeded."""


@dataclass
class ExecutionBudget:
    max_steps: int
    wall_clock_timeout_ms: int
    crawl_cap: int
    started_monotonic: float = field(default_factory=time.monotonic)
    steps_used: int = 0
    crawls_used: int = 0

    def __post_init__(self) -> None:
        if self.max_steps <= 0:
            raise ValueError("max_steps must be positive")
        if self.wall_clock_timeout_ms <= 0:
            raise ValueError("wall_clock_timeout_ms must be positive")
        if self.crawl_cap <= 0:
            raise ValueError("crawl_cap must be positive")

    @property
    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started_monotonic) * 1000)

    @property
    def remaining_steps(self) -> int:
        return self.max_steps - self.steps_used

    @property
    def remaining_ms(self) -> int:
        return self.wall_clock_timeout_ms - self.elapsed_ms

    def check_time(self) -> None:
        if self.elapsed_ms >= self.wall_clock_timeout_ms:
            raise BudgetExceeded(f"wall-clock budget of {self.wall_clock_timeout_ms}ms exceeded")

    def consume_step(self, count: int = 1) -> None:
        if count <= 0:
            raise ValueError("step count must be positive")
        self.check_time()
        if self.steps_used + count > self.max_steps:
            raise BudgetExceeded(f"step budget of {self.max_steps} exceeded")
        self.steps_used += count

    def consume_crawl(self, count: int = 1) -> None:
        if count <= 0:
            raise ValueError("crawl count must be positive")
        self.check_time()
        if self.crawls_used + count > self.crawl_cap:
            raise BudgetExceeded(f"crawl budget of {self.crawl_cap} exceeded")
        self.crawls_used += count

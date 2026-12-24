import time

import pytest

from harness.policy.budgets import BudgetExceeded, ExecutionBudget


def test_step_budget_allows_exact_maximum():
    budget = ExecutionBudget(max_steps=2, wall_clock_timeout_ms=1000, crawl_cap=1)
    budget.consume_step()
    budget.consume_step()
    assert budget.steps_used == 2


def test_step_budget_rejects_excess():
    budget = ExecutionBudget(max_steps=1, wall_clock_timeout_ms=1000, crawl_cap=1)
    budget.consume_step()
    with pytest.raises(BudgetExceeded, match="step budget"):
        budget.consume_step()


def test_crawl_budget_rejects_excess():
    budget = ExecutionBudget(max_steps=1, wall_clock_timeout_ms=1000, crawl_cap=1)
    budget.consume_crawl()
    with pytest.raises(BudgetExceeded, match="crawl budget"):
        budget.consume_crawl()


def test_wall_clock_budget_rejects_expired_deadline():
    budget = ExecutionBudget(
        max_steps=1,
        wall_clock_timeout_ms=10,
        crawl_cap=1,
        started_monotonic=time.monotonic() - 1,
    )
    with pytest.raises(BudgetExceeded, match="wall-clock"):
        budget.consume_step()


def test_invalid_budget_values_fail_fast():
    with pytest.raises(ValueError):
        ExecutionBudget(max_steps=0, wall_clock_timeout_ms=1, crawl_cap=1)
    with pytest.raises(ValueError):
        ExecutionBudget(max_steps=1, wall_clock_timeout_ms=0, crawl_cap=1)
    with pytest.raises(ValueError):
        ExecutionBudget(max_steps=1, wall_clock_timeout_ms=1, crawl_cap=0)

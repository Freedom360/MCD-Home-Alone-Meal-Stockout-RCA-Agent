"""Golden agent tests (PRD §9). Live: call Foundry + Databricks. Run with `pytest -m live`.

Set GOLDEN_RUNS=3 to ask every question several times and check the answers are stable.
"""

from __future__ import annotations

import os

import pytest

from evals.golden import GoldenCase, WarehouseUnavailable, check_answer, load_golden_set, warm_up_warehouse
from src.agent import StockoutAgent, build_agent, summarize_tool_calls
from src.config import ConfigError

CASES = load_golden_set()
RUNS = int(os.getenv("GOLDEN_RUNS", "1"))


@pytest.fixture(scope="session")
def agent() -> StockoutAgent:
    """One deployed agent for the whole session (skips if .env is not configured)."""
    try:
        agent = build_agent(tracing=False)
    except ConfigError as exc:
        pytest.skip(f"live tests need .env: {exc}")
    try:
        warm_up_warehouse()  # keep warehouse cold-start time out of the agent calls
    except WarehouseUnavailable as exc:
        pytest.skip(f"Databricks warehouse unavailable (infrastructure, not the agent): {exc}")
    return agent


@pytest.mark.live
@pytest.mark.parametrize("run", range(RUNS), ids=lambda r: f"run{r + 1}")
@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_golden_case(agent: StockoutAgent, case: GoldenCase, run: int) -> None:
    """The agent calls the governed tool correctly and its answer is fully grounded in the tool output."""
    answer = agent.ask(case.query, keep_context=False)
    problems = check_answer(case, answer)
    assert not problems, (
        f"\nQ: {case.query}\n{summarize_tool_calls(answer)}\n\nA: {answer.text}\n\nProblems:\n- "
        + "\n- ".join(problems)
    )

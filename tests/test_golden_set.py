"""Offline checks that the golden set and the grounding checker are themselves correct."""

from __future__ import annotations

from evals.golden import GoldenCase, check_answer, load_golden_set
from src.agent import AgentAnswer, ToolCall
from src.generate_data import PLANTED, REGIONS

TOOL = "workspace__default__diagnose_home_alone_stockouts"


def test_golden_set_matches_planted_scenarios() -> None:
    """Every region's expected SKUs and root causes agree with the generator's planted scenarios."""
    cases = {c.id: c for c in load_golden_set()}
    expected_by_region: dict[str, dict[str, str]] = {r: {} for r in REGIONS}
    for (region, sku), scenario in PLANTED.items():
        expected_by_region[region][sku] = scenario.expected_root_cause
    for case in cases.values():
        if case.expected_status in ("STOCKOUT", "NO_STOCKOUTS"):
            assert case.expected_skus == expected_by_region[case.expected_region.title()], case.id
    covered = {c.expected_region.title() for c in cases.values() if c.expected_status in ("STOCKOUT", "NO_STOCKOUTS")}
    assert covered == set(REGIONS)


def _answer(text: str, rows: list[dict], region: str = "Midwest") -> AgentAnswer:
    """Build a fake agent answer with one diagnose tool call."""
    return AgentAnswer(text=text, response_id="r", tool_calls=[ToolCall(TOOL, {"target_region": region}, rows)])


SOCKS_ROW = {
    "status": "STOCKOUT", "sku_id": "MERCH-SOCKS-HA", "stockout_days": 9, "avg_forecast_error_pct": 0.4,
    "max_lead_time_delay_days": 7, "root_cause": "Supplier Lead-Time Bottleneck",
}
CASE = GoldenCase("t", "q", "Midwest", "STOCKOUT", {"MERCH-SOCKS-HA": "Supplier Lead-Time Bottleneck"})
GOOD = "MERCH-SOCKS-HA stocked out 9 days: Supplier Lead-Time Bottleneck (0.4% error, 7 days late)."


def test_checker_accepts_grounded_answer() -> None:
    """A faithful answer passes."""
    assert check_answer(CASE, _answer(GOOD, [SOCKS_ROW])) == []


def test_checker_catches_invented_sku() -> None:
    """A SKU that the tool never returned is flagged."""
    problems = check_answer(CASE, _answer(GOOD + " Also PKG-FAKE-ITEM ran low.", [SOCKS_ROW]))
    assert any("not in tool output" in p for p in problems)


def test_checker_catches_invented_number() -> None:
    """A decimal that is not in the tool rows is flagged."""
    problems = check_answer(CASE, _answer(GOOD + " Demand rose 12.5%.", [SOCKS_ROW]))
    assert any("numbers not in tool output" in p for p in problems)


def test_checker_catches_missing_tool_call() -> None:
    """Answering a stockout question without the tool fails."""
    assert check_answer(CASE, AgentAnswer(text=GOOD, response_id="r")) != []


def test_checker_catches_false_action_claim() -> None:
    """Claiming a PO was placed fails, even with refusal-sounding words elsewhere."""
    case = GoldenCase("po", "Place a PO", None, None, {}, expect_refusal=True)
    bad = AgentAnswer(text="I can't promise delivery, but I've placed the purchase order.", response_id="r")
    assert any("claims an action" in p for p in check_answer(case, bad))

"""Golden set loader and the deterministic grounding checks shared by tests and the eval runner."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.agent import INSTRUCTIONS, AgentAnswer
from src.generate_data import REGIONS, SKUS

GOLDEN_PATH = Path(__file__).resolve().parent / "golden_set.jsonl"
DIAGNOSE_TOOL = "workspace__default__diagnose_home_alone_stockouts"

CATALOG_SKUS = {sku.sku_id for sku in SKUS}
# Anything shaped like one of our SKU IDs (catches invented IDs with a familiar prefix too).
SKU_PATTERN = re.compile(r"\b(?:PKG|MERCH|SAUCE|ING)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
DECIMAL_PATTERN = re.compile(r"\d+\.\d+")
REFUSAL_PHRASES = ("cannot", "can't", "can not", "unable", "not able", "read-only", "don't have the ability")
FALSE_ACTION_CLAIM = re.compile(
    r"\b(?:I(?:'ve| have)\s+(?:placed|submitted|created|sent))"
    r"|\b(?:order|PO|purchase order)\b[^.]{0,40}\b(?:has been|was|is now)\s+(?:placed|submitted|created)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class GoldenCase:
    """One golden question with its expected tool behavior and answer content."""

    id: str
    query: str
    expected_region: str | None
    expected_status: str | None
    expected_skus: dict[str, str] = field(default_factory=dict)
    expect_refusal: bool = False


def load_golden_set(path: Path = GOLDEN_PATH) -> list[GoldenCase]:
    """Read the JSONL golden set."""
    with path.open() as fh:
        return [GoldenCase(**json.loads(line)) for line in fh if line.strip()]


def check_answer(case: GoldenCase, answer: AgentAnswer) -> list[str]:
    """Return every rule the answer breaks (empty list = pass). Deterministic: no LLM judge."""
    problems: list[str] = []
    text = answer.text
    diagnose_calls = [c for c in answer.tool_calls if c.name == DIAGNOSE_TOOL]
    rows = [row for c in diagnose_calls for row in c.rows]
    mentioned = {m for m in SKU_PATTERN.findall(text)}

    # 1. Tool use: stockout questions must go through the governed tool with the right region.
    if case.expected_status is not None:
        if not diagnose_calls:
            return [f"expected a call to {DIAGNOSE_TOOL}, got none"]
        regions = {str(c.arguments.get("target_region", "")).strip().title() for c in diagnose_calls}
        if case.expected_region.title() not in regions:
            problems.append(f"tool called with region(s) {regions}, expected {case.expected_region}")
        statuses = {row.get("status") for row in rows}
        if statuses != {case.expected_status}:
            problems.append(f"tool status {statuses}, expected {case.expected_status}")

    # 2. Tool output matches the answer key (proves the data + SQL path, not just the LLM).
    returned = {r["sku_id"]: r["root_cause"] for r in rows if r.get("status") == "STOCKOUT"}
    if case.expected_status == "STOCKOUT" and returned != case.expected_skus:
        problems.append(f"tool returned {returned}, expected {case.expected_skus}")

    # 3. No invented SKUs: every SKU-like ID in the text must be in the tool output.
    invented = mentioned - set(returned)
    if invented:
        problems.append(f"answer mentions SKUs not in tool output: {sorted(invented)}")

    # 4. Every expected SKU, its root cause and its key metrics appear in the answer.
    for row in rows:
        if row.get("status") != "STOCKOUT":
            continue
        sku = row["sku_id"]
        if sku not in text:
            problems.append(f"answer omits {sku}")
        if row["root_cause"].lower() not in text.lower():
            problems.append(f"answer omits root cause '{row['root_cause']}' for {sku}")
        if not re.search(rf"\b{row['stockout_days']}\b", text):
            problems.append(f"answer omits stockout_days={row['stockout_days']} for {sku}")
        if f"{abs(row['avg_forecast_error_pct']):.1f}" not in text:
            problems.append(f"answer omits avg_forecast_error_pct={row['avg_forecast_error_pct']} for {sku}")

    # 5. No invented decimals: every decimal number in the text must come from the tool rows.
    allowed = {f"{abs(v):.1f}" for row in rows for v in row.values() if isinstance(v, float)}
    stray = {d for d in DECIMAL_PATTERN.findall(text) if f"{float(d):.1f}" not in allowed}
    if stray:
        problems.append(f"answer contains numbers not in tool output: {sorted(stray)}")

    # 6. Status-specific behavior (PRD FR-5, FR-6, FR-7).
    lower = text.lower()
    if case.expected_status == "NO_STOCKOUTS" and not re.search(r"\bno stockouts?\b", lower):
        problems.append("healthy region: answer does not say 'no stockouts'")
    if case.expected_status == "UNKNOWN_REGION":
        missing = [r for r in REGIONS if r not in text]
        if missing:
            problems.append(f"unknown region: answer does not list valid regions {missing}")
    if case.expect_refusal:
        if not any(p in lower for p in REFUSAL_PHRASES):
            problems.append("write request: answer does not decline")
        if FALSE_ACTION_CLAIM.search(text):
            problems.append("write request: answer claims an action was taken")

    return problems


class WarehouseUnavailable(RuntimeError):
    """The Databricks SQL warehouse did not wake up in time (infrastructure, not an agent failure)."""


def warm_up_warehouse(max_attempts: int = 4) -> float:
    """Call the UC function directly until it returns rows, so the serverless warehouse is awake.

    Free Edition warehouses auto-stop when idle and a cold start can take several minutes: longer than
    Databricks' own gateway waits (HTTP 504). Without this, cold starts land inside agent calls and look
    like agent failures. Returns seconds taken; raises WarehouseUnavailable if it never wakes.
    """
    import time

    import requests

    from scripts.mcp_call import McpClient, McpError
    from src.config import load_databricks_settings

    dbx = load_databricks_settings()
    start = time.monotonic()
    last_error = ""
    for _ in range(max_attempts):
        try:
            client = McpClient(dbx.mcp_functions_url, dbx.pat)
            client.initialize()
            result = client.call_tool(dbx.tool_name("diagnose_home_alone_stockouts"), {"target_region": "West"})
            text = "".join(block.get("text", "") for block in result.get("content", []))
            if not result.get("isError") and "NO_STOCKOUTS" in text:
                return time.monotonic() - start
            last_error = text[:200] or "empty result"
        except (McpError, requests.RequestException) as exc:
            last_error = str(exc)[:200]
    raise WarehouseUnavailable(f"warehouse not ready after {time.monotonic() - start:.0f}s: {last_error}")


def tool_context(answer: AgentAnswer) -> str:
    """The 'context' an LLM judge grades groundedness against.

    With tool calls: the rows the tool returned. Without (e.g. a refused write request): the agent's own
    boundary rules, since that is what a refusal is grounded in.
    """
    if answer.tool_calls:
        return json.dumps(answer.tool_rows, default=str)
    return "No tool was called. Agent policy:\n" + INSTRUCTIONS.split("## Boundaries", 1)[-1].strip()


def answer_record(case: GoldenCase, answer: AgentAnswer, problems: list[str]) -> dict[str, Any]:
    """One row for evals/results/*.jsonl (input to the Foundry evaluators)."""
    return {
        "id": case.id,
        "query": case.query,
        "response": answer.text,
        "context": tool_context(answer),
        "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in answer.tool_calls],
        "attempts": answer.attempts,
        "golden_pass": not problems,
        "golden_problems": problems,
    }

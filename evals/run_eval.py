"""Foundry evaluation: run the golden set through the agent, then score it with LLM-judge evaluators.

Two layers (PRD §9):
  1. Deterministic golden checks (evals/golden.py): the pass/fail gate.
  2. Groundedness + Relevance (azure-ai-evaluation, 1-5): supporting signal for things exact matching
     can't catch, such as extra claims not supported by the tool output.

Results go to evals/results/ and, with --log-to-foundry, to the project's Evaluations tab.

Usage:
    python -m evals.run_eval
    python -m evals.run_eval --log-to-foundry
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from azure.ai.evaluation import AzureOpenAIModelConfiguration, GroundednessEvaluator, RelevanceEvaluator, evaluate
from azure.identity import DefaultAzureCredential

from evals.golden import answer_record, check_answer, load_golden_set, warm_up_warehouse
from src.agent import build_agent
from src.config import load_foundry_settings

RESULTS_DIR = Path(__file__).resolve().parent / "results"
GROUNDEDNESS_TARGET = 4.0


def judge_model_config() -> AzureOpenAIModelConfiguration:
    """Judge model = the same Foundry resource's deployment, authenticated with Entra ID (no API key)."""
    foundry = load_foundry_settings()
    host = urlparse(foundry.project_endpoint).netloc  # <resource>.services.ai.azure.com
    return AzureOpenAIModelConfiguration(
        azure_endpoint=f"https://{host}",
        azure_deployment=foundry.model_deployment,
        api_version="2024-10-21",
    )


def collect_answers(path: Path) -> tuple[int, int]:
    """Ask every golden question once, apply the deterministic checks, write JSONL. Returns (passed, total)."""
    agent = build_agent(tracing=True)
    print(f"  (warehouse warm-up: {warm_up_warehouse():.0f}s)")
    cases = load_golden_set()
    passed = 0
    with path.open("w") as fh:
        for case in cases:
            answer = agent.ask(case.query, keep_context=False)
            problems = check_answer(case, answer)
            passed += not problems
            fh.write(json.dumps(answer_record(case, answer, problems)) + "\n")
            print(f"  {'PASS' if not problems else 'FAIL'}  {case.id}" + "".join(f"\n        - {p}" for p in problems))
    return passed, len(cases)


def main(argv: list[str] | None = None) -> int:
    """Collect answers, run the evaluators, print a summary. Exit 1 if any gate fails."""
    parser = argparse.ArgumentParser(description="Run the golden set + Foundry evaluators.")
    parser.add_argument("--log-to-foundry", action="store_true", help="upload results to the Evaluations tab")
    ns = parser.parse_args(argv)

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    answers_path = RESULTS_DIR / f"answers-{stamp}.jsonl"

    print("1) Golden checks (deterministic)")
    passed, total = collect_answers(answers_path)

    print("\n2) LLM-judge evaluators (Groundedness, Relevance)")
    credential = DefaultAzureCredential()
    model_config = judge_model_config()
    result = evaluate(
        data=str(answers_path),
        evaluation_name=f"home-alone-stockout-golden-{stamp}",
        evaluators={
            "groundedness": GroundednessEvaluator(model_config, credential=credential),
            "relevance": RelevanceEvaluator(model_config, credential=credential),
        },
        evaluator_config={
            "groundedness": {"column_mapping": {
                "query": "${data.query}", "response": "${data.response}", "context": "${data.context}"}},
            "relevance": {"column_mapping": {"query": "${data.query}", "response": "${data.response}"}},
        },
        azure_ai_project=load_foundry_settings().project_endpoint if ns.log_to_foundry else None,
        output_path=str(RESULTS_DIR / f"eval-{stamp}.json"),
    )

    print("\nPer question:")
    for row in result["rows"]:
        print(f"  {row['inputs.id']:<22} groundedness={row.get('outputs.groundedness.groundedness')}  "
              f"relevance={row.get('outputs.relevance.relevance')}")
        reason = row.get("outputs.groundedness.groundedness_reason")
        if reason and (row.get("outputs.groundedness.groundedness") or 5) < 5:
            print(f"      why: {reason}")

    metrics = result["metrics"]
    groundedness = metrics.get("groundedness.groundedness")
    print("\nSummary")
    print(f"  Golden checks:      {passed}/{total}")
    print(f"  Groundedness (avg): {groundedness:.2f} / 5  (target >= {GROUNDEDNESS_TARGET})")
    print(f"  Relevance (avg):    {metrics.get('relevance.relevance', float('nan')):.2f} / 5")
    if result.get("studio_url"):
        print(f"  Foundry:            {result['studio_url']}")
    print(f"  Files:              {answers_path.name}, eval-{stamp}.json in evals/results/")

    ok = passed == total and groundedness is not None and groundedness >= GROUNDEDNESS_TARGET
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

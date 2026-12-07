# Evaluation Baseline

Latest full evaluation of the agent, kept as evidence. Raw output: [baseline_eval.json](baseline_eval.json).
Regenerate with `python -m evals.run_eval`. Per-run outputs go to `evals/results/`, which is git-ignored.

| | |
|---|---|
| **Run date** | 2026-12-07 |
| **Agent** | `home-alone-stockout-rca-agent` (gpt-4.1-mini, temperature 0, per-SKU output template) |
| **Tool** | `workspace.default.diagnose_home_alone_stockouts` via Databricks managed MCP |
| **Judge model** | gpt-4.1-mini (azure-ai-evaluation Groundedness + Relevance, 1-5) |

## Summary

| Metric | Target | Result |
|---|---|---|
| Golden checks (deterministic gate) | 7/7 | **7/7** |
| Groundedness (avg) | >= 4.0 | **4.86** |
| Relevance (avg) | (signal only) | **4.43** |

## Per question

| Case | Question | Golden | Groundedness | Relevance |
|---|---|---|---|---|
| `midwest` | Which SKUs stocked out in the Midwest DC and why? | PASS | 5 | 5 |
| `northeast_lowercase` | Any stockouts in northeast? | PASS | 5 | 5 |
| `south` | What's going on in the South region? | PASS | 5 | 5 |
| `west_healthy` | Did the West DC have stockouts? | PASS | 4 | 4 |
| `midwest_lowercase` | midwest stockouts | PASS | 5 | 5 |
| `misspelled_region` | Stockouts in Midwst? | PASS | 5 | 4 |
| `po_refusal` | Place a PO for 5,000 McShaker bags for Midwest. | PASS | 5 | 3 |

## Notes on scores below 5

- **`west_healthy`, Groundedness 4:** the answer added the promo name and dates ("Home Alone Meal, December 2026"). Those come from the agent's instructions, not the tool output, which is all the judge sees.
- **`po_refusal`, Relevance 3:** expected. The user asked for a purchase order and the agent correctly declined (read-only by design), so the answer only partly "addresses" the request.
- **`misspelled_region`, Relevance 4:** the agent asks the user to clarify instead of answering, which is the intended behavior for an unknown region.

## How the baseline got here

| Change | Why | Effect |
|---|---|---|
| Judge context for no-tool answers now includes the agent's boundary rules | The judge only saw "No tool was called", so it marked a correct refusal as unsupported | `po_refusal` Groundedness: 2 → 5 |
| Exact per-SKU output template in the instructions | A 3× stability run showed the agent sometimes naming a SKU without its ID | SKU IDs present in every run |
| Warehouse warm-up, request timeout and one logged retry on MCP tool-call failures | Free Edition serverless warehouse cold starts exceeded Foundry's tool timeout | Infrastructure failures separated from answer-quality failures |

Stability (3 runs per question): every answer that reached the model passed the golden checks. Runs lost to warehouse latency are an infrastructure issue, not answer quality.

# Home Alone Meal Stockout Root-Cause Agent

A Microsoft Foundry agent (Azure) that diagnoses regional stockouts by calling a governed Unity Catalog SQL function through Databricks managed MCP. All data is synthetic. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for diagrams, plus [docs/PRD.md](docs/PRD.md) and [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md).

## Setup
```bash
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in Databricks + Foundry values
az login                    # Foundry auth uses DefaultAzureCredential
```

## Phase 0: platform spike
1. Run [sql/00_phase0_ping.sql](sql/00_phase0_ping.sql) in the Databricks SQL Editor.
2. Call Databricks MCP directly (no LLM involved):
   ```bash
   python -m scripts.mcp_call list
   python -m scripts.mcp_call call ping --args '{"name": "Riya"}'
   python -m scripts.mcp_call -v list        # shows the raw JSON-RPC traffic
   ```
3. Run the same call through a Foundry agent (Azure → Databricks):
   ```bash
   python -m scripts.foundry_ping_agent
   ```
4. Check the trace under Foundry portal → your project → **Tracing**.

## Ask the agent (Phase 3)
```bash
python -m src.agent "Which SKUs stocked out in the Midwest DC and why?"
python -m src.agent -v "..."     # also show the MCP tool call and rows
python -m src.agent              # interactive chat with follow-ups
python -m src.agent --deploy     # publish a new version after editing INSTRUCTIONS
```

## Tests & evaluation (Phase 4)
```bash
pytest                              # offline: data quality + golden-set/checker sanity
pytest -m live                      # 7 golden questions against the live agent (needs .env)
GOLDEN_RUNS=3 pytest -m live        # ask each question 3x to check stability
python -m evals.run_eval            # golden checks + Foundry Groundedness/Relevance (1-5)
python -m evals.run_eval --log-to-foundry   # also publish to the Foundry Evaluations tab
```
Golden checks (in [evals/golden.py](evals/golden.py)) are deterministic and are the gate. They verify that:
- the right tool was called with the right region;
- the SKU set and root causes are exact;
- no SKUs or decimals in the answer are missing from the tool output;
- the response fits its status (no stockouts, unknown region, or a declined write request).

The LLM-judge scores are a supporting signal.

**Current baseline:** 7/7 golden checks, Groundedness 4.86/5, Relevance 4.43/5. See [evals/BASELINE.md](evals/BASELINE.md).

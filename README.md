# Home Alone Meal Stockout Root-Cause Agent

A Microsoft Foundry agent (Azure) that diagnoses regional stockouts by calling a governed Unity Catalog SQL function through Databricks managed MCP. All data is synthetic. See [docs/PRD.md](docs/PRD.md) and [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md).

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

## Tests
```bash
pytest            # offline data-quality tests
pytest -m live    # golden agent tests (needs .env)
```

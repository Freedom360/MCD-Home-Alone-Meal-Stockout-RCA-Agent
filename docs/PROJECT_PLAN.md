# Project Plan: Home Alone Meal Stockout Root-Cause Agent

The requirements are in [PRD.md](PRD.md). This plan covers the order of work. Every phase ends with an **exit check** that must pass before the next phase begins. Each phase also lists what you'll learn and what you'll be able to say about it in the interview.

**Total timebox:** about 5.5 hours of focused work. Phase 0 is first because it carries the most risk: if the cross-cloud MCP connection doesn't work, everything after it changes.

---

## Setup checklist (before Phase 0)
- [ ] **Databricks Free Edition workspace.** Note the host. Confirm a serverless SQL warehouse exists and has auto-suspend on.
- [ ] **Databricks PAT.** Generate it in User Settings → Developer → Access tokens. Give it a short expiry.
- [ ] **Azure subscription with free credit.** Create a **Foundry project** at ai.azure.com.
- [ ] **Model deployment.** Use `gpt-4o-mini` or the current mini model. Note the deployment name and region.
- [ ] **Application Insights** resource, connected to the Foundry project (Tracing tab).
- [ ] **Local environment:** Python 3.11+, a venv, VS Code, and Claude Code. Run `az login`, because the SDK uses `DefaultAzureCredential`.
- [ ] **`.env`**, from `.env.example`, with these keys:
  - `DATABRICKS_HOST`
  - `DATABRICKS_PAT`
  - `AZURE_AI_PROJECT_ENDPOINT`
  - `MODEL_DEPLOYMENT_NAME`
  - `APPLICATIONINSIGHTS_CONNECTION_STRING` (optional when the project connection is used)

## Repo layout
```
data/home_alone_promo.csv      # generated, git-ignored
docs/PRD.md  docs/PROJECT_PLAN.md  docs/INTERVIEW_NOTES.md
src/generate_data.py                # seeded generator + inventory ledger
src/agent.py                        # Foundry agent + McpTool
scripts/mcp_call.py                 # direct tools/list + tools/call (spike + demo fallback)
sql/01_silver.sql  sql/02_gold.sql  sql/03_uc_function.sql
tests/test_data_quality.py          # offline
tests/test_agent_golden.py          # -m live
evals/golden_set.jsonl  evals/run_eval.py
.env.example  requirements.txt  pytest.ini
```

---

## Phase 0: Platform spike (45 min)
**Goal:** Prove the full cross-cloud path works with a toy function before writing any real code.

Tasks:
1. In the Databricks SQL Editor, create the toy function: `CREATE FUNCTION workspace.default.ping(name STRING) RETURNS STRING RETURN concat('pong ', name);`.
2. Write `scripts/mcp_call.py`. It sends JSON-RPC `tools/list` and `tools/call` to `https://<host>/api/2.0/mcp/functions/workspace/default`, with `Authorization: Bearer <PAT>`. Confirm two things:
   - `workspace__default__ping` appears in the list;
   - the call returns `pong`.
3. Run `scripts/foundry_ping_agent.py`. It builds a throwaway Foundry agent (`azure-ai-projects` 2.x: `PromptAgentDefinition` + `MCPTool`, label `databricks_uc`) with the PAT in the tool headers and `require_approval="never"`, calls it through the Responses API, then deletes the agent.
4. Ask the agent to "ping Riya". Then confirm the tool call shows in the Foundry **Tracing** waterfall.

**Exit check:** The `curl` / script call works, the agent calls the tool, and the trace is visible.
**If it fails:** Record the exact error; it's a good interview story. Then switch to the fallback in PRD §10: a self-hosted MCP server.
**Learn:** what managed MCP exposes (UC function → tool schema), how Bearer auth flows across clouds, and how Foundry handles MCP tool approval.
**Talking point:** "I de-risked the integration first, with a 2-line function, before building anything on top of it."

---

## Phase 1: Synthetic data + data-quality gates (60 min)
**Files:** `src/generate_data.py`, `tests/test_data_quality.py`, `pytest.ini`, `requirements.txt`

Tasks:
1. Define the SKU catalog and the per-region scenario configuration (PRD §4.3 and §4.5) as typed dataclasses.
2. Simulate each region and SKU day by day with the inventory ledger (PRD §4.4). Use a fixed seed.
3. Write the CSV and print a summary: stockout days per region and SKU.
4. Write the tests:
   - schema and types;
   - no null keys;
   - non-negative quantities;
   - unique keys;
   - 30 consecutive days per region and SKU;
   - ledger identity holds on every row;
   - each planted scenario has `stockout_days > 0` and crosses the right threshold;
   - every healthy SKU has `stockout_days == 0`;
   - running the generator twice produces identical output.

**Exit check:** `pytest tests/test_data_quality.py` passes, and the summary matches PRD §4.5.
**Learn:** how to make synthetic data *causally* correct, not just shaped right.
**Talking point:** "The stockouts aren't random flags. They come out of the ledger, so the root cause is real, and the tests prove it."

---

## Phase 2: Databricks medallion + UC function (60 min)
**Files:** `sql/01_silver.sql`, `sql/02_gold.sql`, `sql/03_uc_function.sql`

Tasks:
1. Upload the CSV to `workspace.default.bronze_home_alone_promo` with the Catalog Explorer UI.
2. **Silver:** cast the types, deduplicate, and filter to the region enum. Add a check query that confirms there are no date gaps.
3. **Gold:** compute the daily metrics, including the rolling 7-day window (PRD §5).
4. **UC function:** aggregate to region × SKU and apply the classification `CASE` and `recommended_action`. Add the `NO_STOCKOUTS` and `UNKNOWN_REGION` status rows. Put the thresholds at the top of the SQL as named constants or a CTE.
5. Grant `EXECUTE` on the function, and the `USE` privileges, to the demo principal.
6. Verify by running `SELECT * FROM diagnose_home_alone_stockouts('Midwest')`, and the same for `' northeast'`, `'South'`, `'West'`, and `'Midwst'`.
7. Rerun `scripts/mcp_call.py` and confirm the real tool now appears.

**Exit check:** All 5 verification queries match PRD §4.5, and the tool appears over MCP.
**Learn:** Delta tables, window functions, SQL table functions, and UC grants.
**Talking point:** "The business rules are governed SQL with grants, so changing a threshold is a reviewed code change, not a prompt change."

---

## Phase 3: Foundry agent (45 min)
**Files:** `src/agent.py`, `.env.example`

Tasks:
1. Load `.env`, create the `AIProjectClient`, and register the `McpTool` with the function's server URL.
2. Write the system prompt. It must:
   - always call the tool for stockout questions;
   - report only the values the tool returns, exactly;
   - present `root_cause` and `recommended_action` as given;
   - handle `NO_STOCKOUTS` and `UNKNOWN_REGION` as described in FR-5 and FR-6;
   - refuse write actions (FR-7).
3. Build a CLI: `python -m src.agent "Which SKUs stocked out in the Midwest?"`. It should print the answer, plus the tool calls in verbose mode.
4. Enable tracing to App Insights.

**Exit check:** The Midwest question returns the correct two SKUs, with their labels and actions, and a trace is visible.
**Learn:** Foundry Agents in SDK 2.x (agent version → Responses API → `mcp_list_tools` / `mcp_call` output items), MCP auth headers vs. project connections, and grounding prompts.
**Talking point:** "The prompt's job is to explain, not decide. All the logic sits behind the tool."

---

## Phase 4: Evals + tracing (60 min)
**Files:** `evals/golden_set.jsonl`, `tests/test_agent_golden.py`, `evals/run_eval.py`

Tasks:
1. Write the 7 golden cases from PRD §9 as JSONL: the query, the expected SKU set, the expected labels, and the expected status.
2. Write the live tests (`-m live`). For each case:
   - assert the right tool was called;
   - assert the SKU set and labels match exactly;
   - assert no SKU appears that isn't in the tool output;
   - assert the numbers in the response appear in the tool output.
3. Write `evals/run_eval.py`. It runs the Foundry Groundedness evaluator, using the agent's tool output as context, and logs the results to the Foundry project.
4. Screenshot the eval results and a trace for the demo fallback.

**Exit check:** 7/7 live tests pass, Groundedness averages ≥ 4, and the screenshots are saved.
**Learn:** the difference between deterministic checks (primary gate) and LLM-as-judge evals (supporting signal).
**Talking point:** "I don't trust an LLM judge alone. The exact-match golden tests are the gate, and Groundedness is the trend line."

---

## Phase 5: Interview prep (60 min)
**Files:** `docs/INTERVIEW_NOTES.md`, plus an architecture diagram (image or Excalidraw)

Tasks:
1. **5-minute demo script:**
   - the problem (30s);
   - the architecture (60s);
   - live Midwest query → trace (90s);
   - West and misspelled-region edge cases (60s);
   - evals and the production path (60s).
2. **Prepared answers** (2–3 sentences each):
   1. Why MCP instead of the SQL connector or Genie?
   2. How does auth work in production? (Entra service principal → OAuth M2M → UC `EXECUTE` grant only.)
   3. What happens when both causes hit, or neither?
   4. How would this scale to thousands of DCs and SKUs?
   5. How do you evaluate a non-deterministic agent?
   6. What would you build next? (`lost_units` impact ranking, threshold backtesting, Databricks → Azure OpenAI batch explanations.)
3. **Fallback kit:** the screenshots, a recorded trace, and `scripts/mcp_call.py` ready to run.
4. **Day-of:** warm the warehouse, confirm the PAT hasn't expired, and run `pytest` once.

**Exit check:** You can give the demo end to end in under 6 minutes without notes.

---

## Definition of done for demo day
- [ ] `pytest` (offline) is green, and `pytest -m live` is 7/7.
- [ ] All 5 verification queries in the Databricks SQL Editor match PRD §4.5.
- [ ] A live agent answer for Midwest has a visible waterfall trace.
- [ ] Groundedness ≥ 4 is recorded in Foundry.
- [ ] No secrets are in git: check with `git log -p | grep -i dapi`, which should return nothing.
- [ ] The fallback kit is ready, and `INTERVIEW_NOTES.md` is rehearsed.

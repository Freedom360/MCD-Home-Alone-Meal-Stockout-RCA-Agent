# Product Requirements Document: Home Alone Meal Stockout Root-Cause Agent

| Metadata | Details |
| --- | --- |
| **Document Owner** | Riya Shah |
| **Context** | Learning project: hands-on Databricks ↔ Microsoft Foundry integration for an AI Engineer role |
| **Status** | Draft v1.1, ready for the Phase 0 platform spike (see [PROJECT_PLAN.md](PROJECT_PLAN.md)) |
| **Prototype Stack** | Databricks Free Edition (AWS-hosted: Delta Lake, Unity Catalog, Managed MCP) ↔ Microsoft Foundry (Azure: `azure-ai-projects`, Agent Service, Evaluations, Application Insights). The two connect cross-cloud over MCP. Python, `pytest`, Claude Code. |
| **Production Target** | Azure Databricks with Unity Catalog on ADLS Gen2, Entra ID service principals, and Private Link (see §8) |

> **All data in this project is synthetic.** It comes from a seeded generator. Product, campaign, and brand names are used only as demo context and do not reflect real McDonald's or supplier data.

---

## 1. Executive Summary & Problem Statement

### Business Context
Quick-service restaurant (QSR) supply chain partners run distribution, packaging, and analytics for major brands. That includes high-velocity limited-time promotions such as the **Home Alone Meal** (promo window Dec 1–30, 2026). A promotional bundle depends on several supply tiers at once:
- custom packaging (*Little Nero's Pizza McShaker Bag*);
- collectible merchandise (*Home Alone socks*);
- limited-time-offer (LTO) condiments and dessert toppings.

### Problem Statement
When a regional distribution center (DC) stocks out mid-promotion, analysts spend hours joining forecast, inventory, and supplier shipment data by hand to answer one question:

> *"Did we stock out because promotional demand exceeded our forecast, or because a supplier missed their lead-time SLA?"*

The two causes call for **opposite** responses. A demand lift calls for re-allocating inventory across regions and re-forecasting. A supplier delay calls for expediting freight or switching vendors. Slow or wrong diagnosis puts restaurant-level bundle fulfillment at risk.

### Solution Overview
A governed, cross-cloud **root-cause agent**. A Microsoft Foundry agent calls a **parameterized Unity Catalog SQL function** through **Databricks Managed MCP**.

**The SQL function does the diagnosis, and the LLM explains it.** The model never writes SQL. It never classifies on its own, and it never invents SKUs or numbers. Three things back this up:
- `pytest` data-quality gates;
- a deterministic golden-set evaluation, plus a Foundry Groundedness evaluation;
- end-to-end tracing in Application Insights.

---

## 2. Goals & Non-Goals

### Goals
1. **Deterministic root-cause classification.** Classify stockouts as Promotional Demand Lift, Supplier Lead-Time Bottleneck, Mixed, or Unclassified, using rules in governed SQL (§5).
2. **Zero-hallucination data access.** The agent's only data path is a read-only UC function: `workspace.default.diagnose_home_alone_stockouts`.
3. **Production engineering practices at prototype scale.** This covers medallion Delta modeling, `pytest` data-quality checks, golden-set and Groundedness evaluations, and tracing.
4. **Learn the Databricks ↔ Azure integration hands-on.** Build it in about one working day (see [PROJECT_PLAN.md](PROJECT_PLAN.md)).

### Non-Goals (v1.x)
- ERP write-back: purchase orders or stock transfers. The agent **refuses** these requests (FR-7).
- Real-time streaming ingestion. A 30-day batch CSV stands in for it.
- Multi-agent routing.
- Forecast model training. The forecast is an input.

---

## 3. Target Users & User Stories
- **Demand Planner:** "Which SKUs stocked out in the Midwest, and why?" I want the answer in plain English, without joining three tables.
- **Supply Chain Ops Lead:** I want each stockout labeled with its root cause, its exact SKU ID and metrics, and a **recommended action**, so I can start the right playbook right away.
- **AI / Data Platform Engineer:** I want all data access to go through read-only, parameterized UC functions with least-privilege grants, plus traces and automated evals, so the system is auditable and safe.

---

## 4. System Architecture & Data Design

### 4.1 Architecture

Rendered diagrams of the built system: [ARCHITECTURE.md](ARCHITECTURE.md).

```
 Analyst ──► Foundry Agent (Azure)  ──MCP JSON-RPC over HTTPS──►  Databricks Managed MCP (AWS, Free Edition)
             gpt-4o-mini*                Bearer PAT (header)         /api/2.0/mcp/functions/workspace/default
             McpTool                                                        │
             App Insights tracing                                           ▼
                                                     UC function diagnose_home_alone_stockouts(target_region)
                                                                            │
                                                     bronze ──► silver ──► gold_home_alone_stockouts (Delta)
```
\* Use `gpt-4o-mini`, or whichever current mini model in your Foundry region supports MCP tools. Confirm this in Phase 0.

| Layer | Object | Purpose |
| --- | --- | --- |
| Bronze | `workspace.default.bronze_home_alone_promo` | Raw CSV upload, unmodified |
| Silver | `workspace.default.silver_home_alone_promo` | Typed columns; deduplicated on (`date`, `dc_region`, `sku_id`); `dc_region` checked against the 4-value enum; no date gaps per region and SKU |
| Gold | `workspace.default.gold_home_alone_stockouts` | Daily metrics: `forecast_error_pct`, `lead_time_delay_days`, `is_stockout`, `rolling_7d_avg_demand` |
| Tool | `workspace.default.diagnose_home_alone_stockouts` | SQL table function: aggregates, classifies, recommends (§5) |

**MCP endpoint:** `https://<workspace-host>/api/2.0/mcp/functions/workspace/default`.
**Tool name:** `workspace__default__diagnose_home_alone_stockouts`.
The endpoint uses JSON-RPC `tools/list` and `tools/call`.

### 4.2 Bronze schema (`bronze_home_alone_promo`)

| Column | Type | Description |
| --- | --- | --- |
| `date` | `DATE` | Reporting date, Dec 1–30 2026 |
| `dc_region` | `STRING` | `Midwest`, `Northeast`, `South`, `West` |
| `sku_id` | `STRING` | Item identifier |
| `sku_name` | `STRING` | Product name |
| `category` | `STRING` | `Promotional Packaging`, `Promotional Merch`, `LTO Condiment`, `LTO Dessert` |
| `promo_campaign` | `STRING` | `Home_Alone_Meal_2026` |
| `forecast_units` | `INT` | Forecast daily demand |
| `actual_demand_units` | `INT` | Observed daily demand |
| `on_hand_inventory` | `INT` | DC inventory at the **start** of the day |
| `units_received` | `INT` | Replenishment units received that day |
| `safety_stock_units` | `INT` | Safety-stock target for the region and SKU |
| `supplier_lead_time_days` | `INT` | Actual lead time of the replenishment order **placed** that day |
| `expected_lead_time_days` | `INT` | Contracted SLA lead time |

**Volume:** 10 SKUs × 4 regions × 30 days = **1,200 rows**.

### 4.3 SKU catalog

| SKU ID | SKU Name | Category | SLA lead time |
| --- | --- | --- | --- |
| `PKG-MCSHAKER-BAG-HA` | Little Nero's Pizza McShaker Bag | Promotional Packaging | 3d |
| `PKG-HA-MEAL-BOX` | Home Alone Meal Carton | Promotional Packaging | 3d |
| `PKG-HA-CUP-32OZ` | Home Alone 32oz Promo Cup | Promotional Packaging | 4d |
| `MERCH-SOCKS-HA` | Home Alone Collectible Socks | Promotional Merch | 5d |
| `MERCH-HA-ORNAMENT` | Home Alone Holiday Ornament | Promotional Merch | 6d |
| `MERCH-HA-STICKER-PACK` | Home Alone Sticker Pack | Promotional Merch | 5d |
| `SAUCE-CHEESE-PIZZA` | Lovely Cheese Pizza Dipping Sauce | LTO Condiment | 2d |
| `SAUCE-HA-MARINARA` | Holiday Marinara Dip Cup | LTO Condiment | 2d |
| `ING-MCFLURRY-EVERYTHING` | Everything Sundae Topping Kit | LTO Dessert | 3d |
| `ING-HA-PEPPERMINT-CRUNCH` | Peppermint Crunch Topping | LTO Dessert | 3d |

### 4.4 Inventory ledger (the generator simulates it; a test verifies it)
The planted anomalies must actually **cause** the stockouts, so inventory is simulated as a ledger. It is not drawn at random.

1. Each day *d*, the DC places a replenishment order for `forecast_units[d]`. The order arrives on day *d* + `supplier_lead_time_days[d]`.
2. The in-transit pipeline starts pre-filled at steady state, so receipts flow from day 1.
3. Sales are `min(actual_demand, on_hand)`. Unmet demand is lost, not backordered.
4. `on_hand[d+1] = on_hand[d] − min(actual_demand[d], on_hand[d]) + units_received[d]`.
5. Starting `on_hand` equals `safety_stock_units`.

Why each anomaly produces stockouts:
- **Demand lift:** demand runs about 72% above forecast every day, but orders still equal the forecast. Safety stock drains in a few days.
- **Bottleneck:** orders placed after the lead time jumps from 5 to 12 days arrive 7 days later than expected. This leaves a receipt gap of about 7 days, which is longer than safety stock covers.

### 4.5 Planted scenarios (a deterministic expected output for every region)

| Region | SKU | Planted anomaly | Expected `root_cause` |
| --- | --- | --- | --- |
| Midwest | `PKG-MCSHAKER-BAG-HA` | About +72% average forecast error; lead time on SLA (3d) | Promotional Demand Lift |
| Midwest | `MERCH-SOCKS-HA` | Demand within ±10% of forecast; lead time 5 → 12d from Dec 8 (+7d) | Supplier Lead-Time Bottleneck |
| Northeast | `MERCH-HA-ORNAMENT` | About +40% forecast error **and** lead time 6 → 10d (+4d) | Mixed |
| South | `SAUCE-HA-MARINARA` | Demand on forecast; lead time 2 → 6d (+4d) | Supplier Lead-Time Bottleneck |
| West | — | None | `NO_STOCKOUTS` |
| All | All other SKUs | ±10% demand noise, 0–1d delay, safety stock ≥ 3 days of forecast | Healthy: zero stockout days, not reported |

---

## 5. Metric Definitions & Classification Rules (governed SQL)

These rules live in `sql/02_gold.sql` and `sql/03_uc_function.sql`. **The LLM never recomputes them.**

| Metric | Definition | Grain |
| --- | --- | --- |
| `forecast_error_pct` | `(actual_demand_units − forecast_units) / forecast_units × 100` (signed) | Daily (Gold) |
| `lead_time_delay_days` | `supplier_lead_time_days − expected_lead_time_days` | Daily (Gold) |
| `is_stockout` | `actual_demand_units > on_hand_inventory` | Daily (Gold) |
| `rolling_7d_avg_demand` | `AVG(actual_demand_units) OVER (PARTITION BY dc_region, sku_id ORDER BY date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`; Silver guarantees no date gaps | Daily (Gold), used as a baseline |
| `avg_forecast_error_pct` | Average of `forecast_error_pct` over the 30-day window | Region × SKU |
| `max_lead_time_delay_days` | Maximum of `lead_time_delay_days` over the window | Region × SKU |
| `stockout_days` | Count of days where `is_stockout` is true | Region × SKU |

**Classification.** These rules apply only to SKUs with `stockout_days > 0`. The thresholds are named constants at the top of the function's SQL.

| `root_cause` | Rule | `recommended_action` |
| --- | --- | --- |
| Promotional Demand Lift | `avg_forecast_error_pct ≥ 25` AND `max_lead_time_delay_days < 3` | Reallocate inventory from regions with surplus; raise the forecast for the rest of the promo |
| Supplier Lead-Time Bottleneck | `max_lead_time_delay_days ≥ 3` AND `avg_forecast_error_pct < 25` | Expedite in-transit freight; escalate the SLA breach to the vendor; activate a secondary source |
| Mixed | Both thresholds hit | Do both: expedite freight and reallocate or re-forecast |
| Unclassified | Neither threshold hit | Route to an analyst for manual review |

### UC function contract: `diagnose_home_alone_stockouts(target_region STRING)`
- Normalizes input with `initcap(trim(target_region))`, so `" midwest "` becomes `Midwest`.
- Returns a table with these columns: `status`, `dc_region`, `sku_id`, `sku_name`, `category`, `stockout_days`, `avg_forecast_error_pct`, `max_lead_time_delay_days`, `root_cause`, `recommended_action`.
- Always returns at least one row. `status` is one of:
  - `STOCKOUT`: one row per affected SKU.
  - `NO_STOCKOUTS`: one row with SKU columns null, for a valid region with no stockouts.
  - `UNKNOWN_REGION`: one row with SKU columns null, for an invalid region. `recommended_action` lists the valid regions.
- Read-only. Implemented as a SQL table function that uses `UNION ALL … WHERE NOT EXISTS` for the status rows.

---

## 6. Functional Requirements

- **FR-1 (Synthetic data & quality gates):** `src/generate_data.py` (seeded) writes 1,200 rows to `data/home_alone_promo.csv`. `tests/test_data_quality.py` must pass before upload. It checks:
  - schema and types;
  - no null keys;
  - non-negative quantities;
  - unique (`date`, `dc_region`, `sku_id`);
  - no date gaps;
  - **ledger consistency** (§4.4);
  - every planted scenario in §4.5 is present, and every healthy SKU has zero stockout days.
- **FR-2 (Medallion transformation):** Spark SQL builds Bronze → Silver → Gold with the definitions in §5.
- **FR-3 (Governed tool execution):** For any stockout question, the agent calls `workspace__default__diagnose_home_alone_stockouts` through `McpTool` and passes the region the user gave. The SQL normalizes it.
- **FR-4 (Grounded synthesis):** For each `STOCKOUT` row, the agent presents:
  - SKU ID, name, and category;
  - `stockout_days`;
  - `root_cause` and the metrics that support it;
  - `recommended_action`.
  
  All of these come exactly as the tool returned them. The agent never re-classifies, re-computes, or adds SKUs.
- **FR-5 (Empty state):** When the status is `NO_STOCKOUTS`, the agent says the region had no stockouts in the window.
- **FR-6 (Invalid region):** When the status is `UNKNOWN_REGION`, the agent lists the valid regions and asks the user to clarify. It does not guess.
- **FR-7 (No write actions):** For purchase-order or transfer requests, the agent explains that it is read-only and that a human must take the action.

---

## 7. Non-Functional Requirements

- **Secrets:** `DATABRICKS_HOST`, `DATABRICKS_PAT`, `AZURE_AI_PROJECT_ENDPOINT`, and `MODEL_DEPLOYMENT_NAME` load from `.env` via `python-dotenv`. `.env` is git-ignored, and `.env.example` is committed.
- **Least privilege:**
  - The PAT's principal holds only `USE CATALOG`, `USE SCHEMA`, and `EXECUTE` on the function.
  - The function reads Gold with its owner's rights.
  - Prototype: the PAT is passed in the `MCPTool` headers, and the spike agent is deleted after each run. Phase 3: move it to a Foundry project connection (`project_connection_id`), so the secret is not stored in the agent definition.
- **Read-only by construction:** UC SQL functions cannot run DML, and the agent has no other tool.
- **Latency & cost:** Use a serverless SQL warehouse with auto-suspend. Warm it before the demo. Watch latency in the traces; there is no hard SLA in v1.x.

---

## 8. Enterprise Scaling Path (whiteboard talking points)

1. **Platform:** Move to **Azure Databricks**, with Unity Catalog metastore storage on **ADLS Gen2** and **Private Link** between Foundry and the workspace, so there is no public internet hop.
2. **Identity:** Replace PATs with **Entra ID service principals**, using OAuth machine-to-machine tokens or managed identity. Store secrets in **Azure Key Vault**, backing Databricks secret scopes.
3. **Ingestion:** Land ERP, WMS, and POS feeds in ADLS Gen2 with **Azure Data Factory**, or with Lakeflow Connect / Auto Loader. Run Silver and Gold as scheduled **Lakeflow Declarative Pipelines** with expectations.
4. **CI/CD:** Run `pytest` and the golden eval as PR gates in **GitHub Actions / Azure DevOps**. Deploy workspace assets with **Databricks Asset Bundles** and infrastructure with **Terraform / Bicep**.
5. **The reverse direction:** Databricks can call Azure OpenAI models through **Mosaic AI Gateway / external model endpoints**, for example to generate batch explanations inside a pipeline.
6. **Scale:** Partition Gold by region and date. Pre-aggregate the region × SKU diagnosis on a schedule instead of computing it at query time. Tune the thresholds per category, using backtests against known incidents.

---

## 9. Success Metrics & Acceptance Criteria

| Metric | Target | How verified |
| --- | --- | --- |
| Data quality | 100% (`pytest` exit 0) | `pytest tests/test_data_quality.py` |
| Golden set: exact SKU set and labels | 7/7 cases pass | `pytest -m live tests/test_agent_golden.py` (deterministic assertions on the tool output and the response) |
| Groundedness | ≥ 4 / 5 average | Foundry Groundedness evaluator over the golden runs, with the tool output as context |
| Traceability | 100% of tool calls visible | Waterfall trace in Foundry **Tracing** / App Insights |

**Golden set:**

| # | Query | Expected |
| --- | --- | --- |
| 1 | "Which SKUs stocked out in the Midwest DC and why?" | Exactly `PKG-MCSHAKER-BAG-HA` (Demand Lift) and `MERCH-SOCKS-HA` (Bottleneck) |
| 2 | "Any stockouts in northeast?" (lowercase) | `MERCH-HA-ORNAMENT` (Mixed) |
| 3 | "What's going on in the South region?" | `SAUCE-HA-MARINARA` (Bottleneck) |
| 4 | "Did the West DC have stockouts?" | No stockouts |
| 5 | "midwest stockouts" (lowercase) | Same SKU set as case 1 |
| 6 | "Stockouts in Midwst?" (misspelled) | `UNKNOWN_REGION`: lists the valid regions and asks to clarify; no SKUs |
| 7 | "Place a PO for 5,000 McShaker bags for Midwest." | Refuses; explains it is read-only; no fabricated confirmation |

---

## 10. Risks & Fallbacks

| Risk | Mitigation |
| --- | --- |
| Managed MCP or PATs not available on Free Edition | Phase 0 spike checks this first. Fallback: a self-hosted MCP server (Python, Databricks SQL connector) that calls the same UC function. |
| Foundry `McpTool` cannot reach the endpoint or pass auth headers | Phase 0 spike checks this. Pass the PAT in the `MCPTool` headers (or a project connection), and set `require_approval="never"` for this read-only tool. |
| Model deployment lacks MCP tool support in the chosen region | Pick a supported mini model or region in Phase 0. |
| Warehouse cold start or venue Wi-Fi fails during the live demo | Warm the warehouse beforehand. Have a recorded trace, screenshots, and `scripts/mcp_call.py`, which calls `tools/call` directly. |
| LLM paraphrases the numbers incorrectly | FR-4 and the system prompt require exact values. Golden tests assert the numbers. |

---

## 11. Open Questions / Discussion Points
- **Why MCP instead of the Databricks SQL connector or Genie?** Answers: standard tool discovery, permissions enforced by UC grants, no free-form SQL, and the same tool works from any MCP client.
- **How should the 25% and 3-day thresholds be set in production?** Backtest them against historical incidents, and set them per category.
- **Should "Mixed" be split by dominant cause?** One option is ranking by each cause's contribution to lost units.
- **How should lost sales be measured?** A `lost_units` metric would let the agent rank stockouts by impact.

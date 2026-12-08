# Architecture

A Microsoft Foundry agent on Azure answers stockout questions by calling a governed Unity Catalog SQL function. It reaches that function through the Databricks managed MCP server, which runs on AWS (Free Edition). SQL decides the root cause. The LLM only explains the rows SQL returns.

## System overview

```mermaid
flowchart LR
    analyst(["Analyst<br/>CLI · src/agent.py"])

    subgraph azure["Microsoft Foundry · Azure"]
        agent["Prompt agent<br/>home-alone-stockout-rca-agent<br/>gpt-4.1-mini · temperature 0"]
        conn[("Project connection<br/>databricks-mcp<br/>Bearer PAT")]
        appi["Application Insights<br/>traces"]
    end

    subgraph dbx["Databricks Free Edition · AWS"]
        mcp["Managed MCP server<br/>/api/2.0/mcp/functions/workspace/default"]
        fn["UC SQL function<br/>diagnose_home_alone_stockouts(target_region)<br/>classifies root cause + action"]
        subgraph medallion["Delta tables · workspace.default"]
            bronze[("Bronze<br/>raw CSV")]
            silver[("Silver<br/>typed · deduped · CHECK constraints")]
            gold[("Gold<br/>forecast error · delay · is_stockout")]
        end
        wh["Serverless SQL warehouse"]
    end

    gen["src/generate_data.py<br/>seeded synthetic data"] -- "CSV upload" --> bronze
    bronze --> silver --> gold
    gold --> fn
    fn -. "runs on" .-> wh

    analyst -- "question" --> agent
    agent -- "MCP tools/call<br/>JSON-RPC over HTTPS" --> mcp
    conn -. "auth header" .-> mcp
    mcp --> fn
    fn -- "rows: status, sku_id,<br/>root_cause, action" --> mcp
    mcp --> agent
    agent -- "grounded answer" --> analyst
    agent -. "OpenTelemetry" .-> appi
```

## One question, step by step

```mermaid
sequenceDiagram
    autonumber
    actor A as Analyst
    participant F as Foundry agent (Azure)
    participant M as Databricks managed MCP (AWS)
    participant U as UC function + Gold table

    A->>F: "Which SKUs stocked out in the Midwest DC and why?"
    F->>M: tools/list (allowed_tools = diagnose_home_alone_stockouts)
    M-->>F: tool name + input schema
    F->>M: tools/call {"target_region": "Midwest"}
    M->>U: SELECT * FROM diagnose_home_alone_stockouts('Midwest')
    U-->>M: 2 rows (STOCKOUT, sku_id, root_cause, recommended_action)
    M-->>F: {"columns": [...], "rows": [...]}
    F-->>A: Per-SKU answer using only the returned rows
    Note over F,U: Read-only tool and require_approval="never".<br/>The LLM explains SQL's labels and never invents SKUs or numbers.
```

## Quality gates

```mermaid
flowchart LR
    subgraph offline["Offline · pytest"]
        dq["tests/test_data_quality.py<br/>schema · ledger · planted scenarios"]
        gs["tests/test_golden_set.py<br/>golden set matches the generator"]
    end
    subgraph live["Live · needs .env"]
        golden["tests/test_agent_golden.py<br/>7 golden questions<br/>exact SKU + root cause checks"]
        evalr["evals/run_eval.py<br/>Groundedness + Relevance<br/>LLM judge (1-5)"]
    end
    dq --> golden
    gs --> golden
    golden --> evalr
    evalr --> base["evals/BASELINE.md<br/>7/7 · Groundedness 4.86"]
```

## Key design choices

| Choice | Why |
|---|---|
| Classification in governed SQL, not the LLM | Deterministic, testable, and auditable. The same input always gives the same label. |
| Managed MCP instead of a custom server or SQL connector | No server to host. Unity Catalog permissions apply to the tool. Foundry can call it natively. |
| One parameterized, read-only function as the only tool | The agent can't run arbitrary SQL or write data. |
| Credentials in a Foundry project connection | Foundry rejects secrets in tool headers, and this keeps the PAT out of code. |
| Status rows (`STOCKOUT`, `NO_STOCKOUTS`, `UNKNOWN_REGION`) | A healthy region and a misspelled region give different answers. |
| Deterministic golden checks before the LLM judge | Exact checks are the gate. Judge scores are a supporting signal. |

**Production on Azure Databricks:** use Entra ID OAuth (machine-to-machine) with a service principal instead of a PAT, Unity Catalog on ADLS Gen2, and Private Link between Foundry and the workspace.

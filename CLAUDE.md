# Supply Chain Agent Engineering Standards

- Always use Python type hints and clean docstrings.
- Never hardcode secrets; load all credentials via `python-dotenv` from `.env` (see `.env.example`).
- Any SQL executed by an agent must be a read-only SELECT or a parameterized Unity Catalog function.
- Every data pipeline change must pass the `pytest` data quality checks in `tests/`.
- Root-cause classification lives in governed SQL (`sql/03_uc_function.sql`); the LLM explains it and never invents SKUs or numbers.

## Layout
- `src/generate_data.py`: seeded synthetic Home Alone Meal dataset → `data/home_alone_promo.csv`
- `sql/`: Databricks Silver, Gold and UC function DDL (run in the Databricks SQL Editor)
- `src/agent.py`: Microsoft Foundry agent calling the Databricks managed MCP server
- `tests/`: data-quality tests (offline) and golden agent tests (`-m live`, needs `.env`)
- `evals/`: golden set + Foundry evaluation runner

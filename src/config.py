"""Load project settings from `.env` (never hardcode secrets)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    """Raised when a required setting is missing from the environment."""


def _require(name: str) -> str:
    """Return the env var `name`, or raise a ConfigError that names it."""
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(f"Missing {name}. Copy .env.example to .env and fill it in.")
    return value


@dataclass(frozen=True)
class DatabricksSettings:
    """Connection settings for the Databricks managed MCP server."""

    host: str
    pat: str
    catalog: str
    schema: str

    @property
    def mcp_functions_url(self) -> str:
        """URL of the managed MCP server exposing UC functions in catalog.schema."""
        return f"https://{self.host}/api/2.0/mcp/functions/{self.catalog}/{self.schema}"

    def tool_name(self, function_name: str) -> str:
        """MCP tool name Databricks assigns to a UC function: catalog__schema__function."""
        return f"{self.catalog}__{self.schema}__{function_name}"


@dataclass(frozen=True)
class FoundrySettings:
    """Connection settings for the Microsoft Foundry project."""

    project_endpoint: str
    model_deployment: str
    mcp_connection_name: str
    appinsights_connection_string: str | None


def load_databricks_settings() -> DatabricksSettings:
    """Read Databricks settings from `.env` / the environment."""
    load_dotenv()
    host = _require("DATABRICKS_HOST").removeprefix("https://").rstrip("/")
    return DatabricksSettings(
        host=host,
        pat=_require("DATABRICKS_PAT"),
        catalog=os.getenv("DATABRICKS_CATALOG", "workspace"),
        schema=os.getenv("DATABRICKS_SCHEMA", "default"),
    )


def load_foundry_settings() -> FoundrySettings:
    """Read Foundry settings from `.env` / the environment."""
    load_dotenv()
    return FoundrySettings(
        project_endpoint=_require("AZURE_AI_PROJECT_ENDPOINT"),
        model_deployment=os.getenv("MODEL_DEPLOYMENT_NAME", "gpt-4.1-mini"),
        mcp_connection_name=os.getenv("FOUNDRY_MCP_CONNECTION_NAME", "databricks-mcp"),
        appinsights_connection_string=os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING") or None,
    )

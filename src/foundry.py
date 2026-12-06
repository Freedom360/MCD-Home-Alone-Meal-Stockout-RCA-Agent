"""Shared Microsoft Foundry plumbing: project client, tracing, and the Databricks MCP tool."""

from __future__ import annotations

import sys

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import MCPTool
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import DefaultAzureCredential

from src.config import DatabricksSettings, FoundrySettings

MCP_SERVER_LABEL = "databricks_uc"


def get_project_client(foundry: FoundrySettings) -> AIProjectClient:
    """Authenticated Foundry project client (uses `az login` / managed identity via DefaultAzureCredential)."""
    return AIProjectClient(endpoint=foundry.project_endpoint, credential=DefaultAzureCredential())


def enable_tracing(project: AIProjectClient, foundry: FoundrySettings) -> bool:
    """Send OpenTelemetry traces to the project's Application Insights. Returns True if enabled."""
    try:
        from azure.ai.projects.telemetry import AIProjectInstrumentor
        from azure.monitor.opentelemetry import configure_azure_monitor

        conn = foundry.appinsights_connection_string or project.telemetry.get_application_insights_connection_string()
        configure_azure_monitor(connection_string=conn)
        AIProjectInstrumentor().instrument(enable_content_recording=True)
        return True
    except Exception as exc:  # tracing is optional; report and continue
        print(f"[tracing disabled] {exc}", file=sys.stderr)
        return False


def resolve_connection_id(project: AIProjectClient, connection_name: str) -> str:
    """Return the full resource id of the project connection that stores the Databricks PAT."""
    try:
        return project.connections.get(connection_name).id
    except ResourceNotFoundError as exc:
        raise SystemExit(
            f"Foundry connection '{connection_name}' not found. Create it in the Foundry portal "
            "(Custom keys: key 'Authorization', value 'Bearer <DATABRICKS_PAT>') "
            "or set FOUNDRY_MCP_CONNECTION_NAME in .env."
        ) from exc


def databricks_mcp_tool(dbx: DatabricksSettings, connection_id: str, functions: list[str]) -> MCPTool:
    """MCP tool for the Databricks managed server, restricted to the given UC functions.

    Auth comes from a Foundry project connection: Foundry rejects secrets in `headers`, so the PAT
    never appears in the agent definition. Production: Entra ID OAuth to Azure Databricks.
    """
    return MCPTool(
        server_label=MCP_SERVER_LABEL,
        server_url=dbx.mcp_functions_url,
        server_description="Databricks Unity Catalog functions (read-only, governed).",
        project_connection_id=connection_id,
        allowed_tools=[dbx.tool_name(fn) for fn in functions],
        require_approval="never",  # read-only tools; production could use "always" + human review
    )

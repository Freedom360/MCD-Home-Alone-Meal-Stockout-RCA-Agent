"""Phase 0 spike: a throwaway Foundry agent that calls the Databricks `ping` UC function over MCP.

Proves the full cross-cloud path:
    Foundry agent (Azure) --MCP/HTTPS + Bearer PAT--> Databricks managed MCP (AWS) --> UC function

Uses azure-ai-projects 2.x (Foundry Agents: PromptAgentDefinition + Responses API).

Usage:
    az login
    python -m scripts.foundry_ping_agent
    python -m scripts.foundry_ping_agent --prompt "ping Riya" --keep   # keep the agent for the portal
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from azure.ai.projects import AIProjectClient
from azure.core.exceptions import ResourceNotFoundError
from azure.ai.projects.models import MCPTool, PromptAgentDefinition
from azure.identity import DefaultAzureCredential

from src.config import DatabricksSettings, FoundrySettings, load_databricks_settings, load_foundry_settings

AGENT_NAME = "phase0-databricks-ping"
INSTRUCTIONS = (
    "You are a connectivity test agent. When asked to ping someone, call the Databricks "
    "ping tool with their name and reply with exactly what the tool returned."
)


def enable_tracing(project: AIProjectClient, foundry: FoundrySettings) -> bool:
    """Send OpenTelemetry traces to the project's Application Insights. Returns True if enabled."""
    try:
        from azure.ai.projects.telemetry import AIProjectInstrumentor
        from azure.monitor.opentelemetry import configure_azure_monitor

        conn = foundry.appinsights_connection_string or project.telemetry.get_application_insights_connection_string()
        configure_azure_monitor(connection_string=conn)
        AIProjectInstrumentor().instrument(enable_content_recording=True)
        return True
    except Exception as exc:  # tracing is optional for the spike; report and continue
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


def build_mcp_tool(dbx: DatabricksSettings, connection_id: str) -> MCPTool:
    """MCP tool pointing at the Databricks managed server, restricted to the ping function.

    Auth comes from a Foundry project connection: Foundry rejects secrets in `headers`, so the PAT
    never appears in the agent definition. Production: Entra ID OAuth to Azure Databricks.
    """
    return MCPTool(
        server_label="databricks_uc",
        server_url=dbx.mcp_functions_url,
        server_description="Databricks Unity Catalog functions (read-only).",
        project_connection_id=connection_id,
        allowed_tools=[dbx.tool_name("ping")],
        require_approval="never",  # read-only tool; production could use "always" + human review
    )


def summarize_output(output: list[Any]) -> None:
    """Print the MCP-related items Foundry recorded for this response."""
    for item in output:
        kind = getattr(item, "type", "?")
        if kind == "mcp_list_tools":
            print(f"[mcp_list_tools] {[t.name for t in item.tools]}")
        elif kind == "mcp_call":
            print(f"[mcp_call] {item.name}({item.arguments}) -> {item.output!r}")
            if getattr(item, "error", None):
                print(f"[mcp_call error] {json.dumps(item.error, default=str)}")
        elif kind == "mcp_approval_request":
            print(f"[mcp_approval_request] {item.name} (approval mode is not 'never'?)")


def main(argv: list[str] | None = None) -> int:
    """Create the agent, ask it to ping, print the tool trace and answer, then clean up."""
    parser = argparse.ArgumentParser(description="Foundry -> Databricks MCP connectivity spike.")
    parser.add_argument("--prompt", default="Please ping Riya.")
    parser.add_argument("--keep", action="store_true", help="don't delete the agent afterwards")
    ns = parser.parse_args(argv)

    dbx = load_databricks_settings()
    foundry = load_foundry_settings()

    project = AIProjectClient(endpoint=foundry.project_endpoint, credential=DefaultAzureCredential())
    tracing = enable_tracing(project, foundry)
    connection_id = resolve_connection_id(project, foundry.mcp_connection_name)
    print(f"Using Foundry connection '{foundry.mcp_connection_name}'", file=sys.stderr)

    agent = project.agents.create_version(
        agent_name=AGENT_NAME,
        definition=PromptAgentDefinition(
            model=foundry.model_deployment,
            instructions=INSTRUCTIONS,
            tools=[build_mcp_tool(dbx, connection_id)],
            temperature=0,
        ),
    )
    print(f"Agent {agent.name} v{agent.version} created", file=sys.stderr)

    try:
        openai_client = project.get_openai_client()
        response = openai_client.responses.create(
            input=ns.prompt,
            extra_body={"agent_reference": {"name": agent.name, "type": "agent_reference"}},
        )
        summarize_output(response.output)
        print(f"\nAgent answer: {response.output_text}")
        if tracing:
            print("Trace: Foundry portal -> your project -> Tracing (may take ~1-2 min to appear).", file=sys.stderr)
    finally:
        if not ns.keep:
            project.agents.delete_version(agent_name=agent.name, agent_version=agent.version)
            print(f"Agent {agent.name} v{agent.version} deleted", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

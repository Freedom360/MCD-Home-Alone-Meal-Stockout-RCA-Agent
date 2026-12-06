"""Phase 0 spike: a throwaway Foundry agent that calls the Databricks `ping` UC function over MCP.

Proves the full cross-cloud path:
    Foundry agent (Azure) --MCP/HTTPS + project connection--> Databricks managed MCP (AWS) --> UC function

Usage:
    az login
    python -m scripts.foundry_ping_agent
    python -m scripts.foundry_ping_agent --prompt "ping Riya" --keep   # keep the agent for the portal
"""

from __future__ import annotations

import argparse
import sys

from azure.ai.projects.models import PromptAgentDefinition

from src.agent import summarize_tool_calls, parse_output
from src.config import load_databricks_settings, load_foundry_settings
from src.foundry import databricks_mcp_tool, enable_tracing, get_project_client, resolve_connection_id

AGENT_NAME = "phase0-databricks-ping"
INSTRUCTIONS = (
    "You are a connectivity test agent. When asked to ping someone, call the Databricks "
    "ping tool with their name and reply with exactly what the tool returned."
)


def main(argv: list[str] | None = None) -> int:
    """Create the agent, ask it to ping, print the tool trace and answer, then clean up."""
    parser = argparse.ArgumentParser(description="Foundry -> Databricks MCP connectivity spike.")
    parser.add_argument("--prompt", default="Please ping Riya.")
    parser.add_argument("--keep", action="store_true", help="don't delete the agent afterwards")
    ns = parser.parse_args(argv)

    dbx = load_databricks_settings()
    foundry = load_foundry_settings()
    project = get_project_client(foundry)
    tracing = enable_tracing(project, foundry)
    connection_id = resolve_connection_id(project, foundry.mcp_connection_name)

    agent = project.agents.create_version(
        agent_name=AGENT_NAME,
        definition=PromptAgentDefinition(
            model=foundry.model_deployment,
            instructions=INSTRUCTIONS,
            tools=[databricks_mcp_tool(dbx, connection_id, ["ping"])],
            temperature=0,
        ),
    )
    print(f"Agent {agent.name} v{agent.version} created", file=sys.stderr)
    try:
        response = project.get_openai_client().responses.create(
            input=ns.prompt,
            extra_body={"agent_reference": {"name": agent.name, "type": "agent_reference"}},
        )
        answer = parse_output(response)
        print(summarize_tool_calls(answer))
        print(f"\nAgent answer: {answer.text}")
        if tracing:
            print("Trace: Foundry portal -> your project -> Tracing (may take ~1-2 min to appear).", file=sys.stderr)
    finally:
        if not ns.keep:
            project.agents.delete_version(agent_name=agent.name, agent_version=agent.version)
            print(f"Agent {agent.name} v{agent.version} deleted", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

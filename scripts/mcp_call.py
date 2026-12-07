"""Talk to the Databricks managed MCP server by hand (Phase 0 spike + demo fallback).

Sends raw JSON-RPC 2.0 over HTTPS (MCP "Streamable HTTP" transport) so you can see
exactly what Foundry's McpTool does behind the scenes:

    initialize -> notifications/initialized -> tools/list | tools/call

Usage:
    python -m scripts.mcp_call list
    python -m scripts.mcp_call call ping --args '{"name": "Riya"}'
    python -m scripts.mcp_call call diagnose_home_alone_stockouts --args '{"target_region": "Midwest"}'
    add --verbose to print every request/response
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from typing import Any

import requests

from src.config import ConfigError, DatabricksSettings, load_databricks_settings

PROTOCOL_VERSION = "2025-06-18"
TIMEOUT_S = 240  # Free Edition serverless warehouse cold start can take 1-2 min


class McpError(RuntimeError):
    """Raised when the MCP server returns a JSON-RPC error or an unexpected response."""


class McpClient:
    """Minimal MCP client for a single Streamable-HTTP server."""

    def __init__(self, url: str, token: str, verbose: bool = False) -> None:
        """Create a client for `url`, authenticating with a Bearer `token`."""
        self.url = url
        self.verbose = verbose
        self._ids = itertools.count(1)
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
        )

    def _log(self, label: str, payload: Any) -> None:
        """Print a request or response when verbose mode is on."""
        if self.verbose:
            print(f"\n--- {label} ---\n{json.dumps(payload, indent=2)}", file=sys.stderr)

    @staticmethod
    def _parse_body(resp: requests.Response) -> dict[str, Any]:
        """Return the JSON-RPC message from a JSON or Server-Sent-Events response."""
        content_type = resp.headers.get("Content-Type", "")
        if "text/event-stream" in content_type:
            messages = [
                json.loads(line[len("data:"):].strip())
                for line in resp.text.splitlines()
                if line.startswith("data:") and line[len("data:"):].strip()
            ]
            if not messages:
                raise McpError("Empty event stream from MCP server")
            return messages[-1]
        return resp.json()

    def _post(self, payload: dict[str, Any]) -> requests.Response:
        """POST one JSON-RPC message, raising a readable error on HTTP failure."""
        self._log(f"request {payload.get('method')}", payload)
        resp = self._session.post(self.url, json=payload, timeout=TIMEOUT_S)
        if resp.status_code >= 400:
            hint = {
                401: "PAT invalid or expired.",
                403: "PAT's user lacks permission (USE CATALOG/SCHEMA, EXECUTE).",
                404: "Wrong host/catalog/schema, or managed MCP not available in this workspace.",
            }.get(resp.status_code, "")
            raise McpError(f"HTTP {resp.status_code} from {self.url}. {hint}\n{resp.text[:500]}")
        return resp

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send a JSON-RPC request and return its `result`."""
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": next(self._ids), "method": method}
        if params is not None:
            payload["params"] = params
        message = self._parse_body(self._post(payload))
        self._log(f"response {method}", message)
        if "error" in message:
            raise McpError(f"{method} failed: {message['error']}")
        return message.get("result", {})

    def notify(self, method: str) -> None:
        """Send a JSON-RPC notification (no id, no response expected)."""
        self._post({"jsonrpc": "2.0", "method": method})

    def initialize(self) -> dict[str, Any]:
        """Run the MCP handshake and keep the session id if the server issues one."""
        payload = {
            "jsonrpc": "2.0",
            "id": next(self._ids),
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "stockout-rca-mcp-call", "version": "0.1"},
            },
        }
        resp = self._post(payload)
        session_id = resp.headers.get("Mcp-Session-Id")
        if session_id:
            self._session.headers["Mcp-Session-Id"] = session_id
        message = self._parse_body(resp)
        self._log("response initialize", message)
        if "error" in message:
            raise McpError(f"initialize failed: {message['error']}")
        self.notify("notifications/initialized")
        return message.get("result", {})

    def list_tools(self) -> list[dict[str, Any]]:
        """Return the tools the server exposes (one per UC function you can EXECUTE)."""
        return self.request("tools/list").get("tools", [])

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Invoke a tool and return the raw MCP result (content blocks + isError)."""
        return self.request("tools/call", {"name": name, "arguments": arguments})


def _print_tools(tools: list[dict[str, Any]]) -> None:
    """Pretty-print tool names, descriptions and parameters."""
    if not tools:
        print("No tools found. Create a function in this catalog.schema (see sql/00_phase0_ping.sql).")
        return
    for tool in tools:
        params = tool.get("inputSchema", {}).get("properties", {})
        print(f"- {tool['name']}({', '.join(params)})")
        if tool.get("description"):
            print(f"    {tool['description']}")


def _print_result(result: dict[str, Any]) -> None:
    """Print a tool result, pretty-printing JSON text blocks."""
    if result.get("isError"):
        print("Tool reported an error:", file=sys.stderr)
    for block in result.get("content", []):
        text = block.get("text", json.dumps(block))
        try:
            print(json.dumps(json.loads(text), indent=2))
        except (json.JSONDecodeError, TypeError):
            print(text)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="Call the Databricks managed MCP server directly.")
    parser.add_argument("--verbose", "-v", action="store_true", help="print raw JSON-RPC traffic")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="tools/list")
    call = sub.add_parser("call", help="tools/call")
    call.add_argument("function", help="UC function name (e.g. ping) or full MCP tool name")
    call.add_argument("--args", default="{}", help="JSON object of tool arguments")
    ns = parser.parse_args(argv)

    try:
        settings: DatabricksSettings = load_databricks_settings()
    except ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    client = McpClient(settings.mcp_functions_url, settings.pat, verbose=ns.verbose)
    print(f"MCP server: {settings.mcp_functions_url}", file=sys.stderr)

    try:
        info = client.initialize()
        server = info.get("serverInfo", {})
        print(f"Connected: {server.get('name', '?')} {server.get('version', '')}".rstrip(), file=sys.stderr)
        if ns.command == "list":
            _print_tools(client.list_tools())
        else:
            name = ns.function if "__" in ns.function else settings.tool_name(ns.function)
            _print_result(client.call_tool(name, json.loads(ns.args)))
    except (McpError, requests.RequestException) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

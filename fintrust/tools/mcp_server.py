"""MCP-compatible adapter exposing the approved read-only evidence tools.

Run:  python -m fintrust.tools.mcp_server            (stdio transport)
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import evidence

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

server = MCPServer(
    name="fintrust-evidence",
    instructions="Read-only FinTrust Bank evidence tools (synthetic training data). No write operations exist.",
)


@server.tool(annotations=READ_ONLY)
def get_transaction(transaction_id: str, customer_id: str) -> dict[str, Any]:
    """Fetch a transaction record from core banking (read-only)."""
    return evidence.get_transaction(transaction_id, customer_id).model_dump()


@server.tool(annotations=READ_ONLY)
def get_device_and_auth(transaction_id: str, customer_id: str) -> dict[str, Any]:
    """Fetch device recognition, authentication event and recent login evidence (read-only)."""
    return evidence.get_device_and_auth(transaction_id, customer_id).model_dump()


@server.tool(annotations=READ_ONLY)
def get_customer_history(customer_id: str, transaction_id: str) -> dict[str, Any]:
    """Fetch customer profile, dispute history, verified confirmations and related transactions (read-only)."""
    return evidence.get_customer_history(customer_id, transaction_id).model_dump()


@server.tool(annotations=READ_ONLY)
def search_policy(query: str, allegation_type: str | None = None) -> dict[str, Any]:
    """Retrieve versioned synthetic policy passages with citations, or an explicit abstention."""
    return evidence.search_policy(query, allegation_type).model_dump()


if __name__ == "__main__":
    server.run("stdio")

"""
Response formatters — token budgeting and output formatting.

Ensures all MCP tool responses stay within the token budget
and are consistently formatted.
"""

from __future__ import annotations

import json
from typing import Any

import orjson

# Token budget constants
MAX_NODES = 50
TOKEN_ESTIMATE_DIVISOR = 4  # rough: 1 token ≈ 4 chars of JSON


def format_response(
    data: dict[str, Any],
    max_nodes: int = MAX_NODES,
) -> dict[str, Any]:
    """
    Format a tool response with token budgeting.

    Adds:
      - token_estimate: estimated token count
      - truncated: whether results were truncated
    """
    # Truncate node lists if needed
    truncated = False
    for key, value in data.items():
        if isinstance(value, list) and len(value) > max_nodes:
            data[key] = value[:max_nodes]
            truncated = True

    # Compute token estimate
    json_str = orjson.dumps(data).decode("utf-8")
    token_estimate = len(json_str) // TOKEN_ESTIMATE_DIVISOR

    data["token_estimate"] = token_estimate
    if truncated:
        data["truncated"] = True
        data["max_nodes"] = max_nodes

    return data


def format_node(node: dict[str, Any]) -> dict[str, Any]:
    """Format a single node for output — remove internal fields."""
    result = {}
    for k, v in node.items():
        # Clean up column name prefixes from Kuzu (e.g., "n.name" → "name")
        clean_key = k.split(".")[-1] if "." in k else k
        if v is not None and v != "" and v != []:
            result[clean_key] = v
    return result


def format_nodes(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format a list of nodes for output."""
    return [format_node(n) for n in nodes]


def format_error(message: str) -> dict[str, Any]:
    """Format an error response."""
    return {
        "error": message,
        "token_estimate": len(message) // TOKEN_ESTIMATE_DIVISOR,
    }


def format_graph_stats(counts: dict[str, int]) -> dict[str, Any]:
    """Format graph statistics."""
    total = sum(counts.values())
    return format_response({
        "total_nodes": total,
        "node_counts": counts,
    })

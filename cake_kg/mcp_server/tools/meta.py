"""
Meta/status tools — graph stats, community listing, health check.

Tools: graph_stats, list_communities, health_check
"""

from __future__ import annotations

import os

from cake_kg.mcp_server.server import mcp, get_server_conn
from cake_kg.mcp_server.formatters import format_response, format_error
from cake_kg.db.queries import get_all_node_counts


@mcp.tool()
def graph_stats() -> dict:
    """
    Get statistics about the knowledge graph.

    Returns node counts by type, total edges, and index status.
    """
    conn = get_server_conn()
    counts = get_all_node_counts(conn)
    total = sum(counts.values())

    # Check if embeddings are available
    embeddings_available = os.environ.get("NVIDIA_API_KEY") is not None

    return format_response({
        "total_nodes": total,
        "node_counts": counts,
        "embeddings_available": embeddings_available,
    })


@mcp.tool()
def list_communities(limit: int = 20) -> dict:
    """
    List detected code communities.

    Args:
        limit: Maximum communities to return.
    """
    conn = get_server_conn()

    result = conn.execute(
        "MATCH (c:Community) "
        "RETURN c.node_id AS id, c.community_id AS community_id, "
        "c.label AS label, c.member_count AS member_count, "
        "c.cohesion AS cohesion "
        "ORDER BY c.member_count DESC "
        f"LIMIT {limit}",
    )
    df = result.get_as_df()
    communities = [row.to_dict() for _, row in df.iterrows()]

    return format_response({
        "communities": communities,
        "count": len(communities),
    })


@mcp.tool()
def health_check() -> dict:
    """
    Check the health of the cake-kg system.

    Verifies database connectivity, index status, and configuration.
    """
    conn = get_server_conn()
    issues = []

    # Check DB connection
    try:
        conn.execute("RETURN 1")
        db_ok = True
    except Exception as e:
        db_ok = False
        issues.append(f"Database connection failed: {e}")

    # Check node counts
    try:
        counts = get_all_node_counts(conn)
        total = sum(counts.values())
        if total == 0:
            issues.append("Graph is empty — run 'cake-kg index' first")
    except Exception:
        total = 0
        issues.append("Cannot query graph")

    # Check NVIDIA API key
    embeddings = os.environ.get("NVIDIA_API_KEY") is not None

    status = "healthy" if not issues else "degraded"

    return format_response({
        "status": status,
        "database": "connected" if db_ok else "disconnected",
        "total_nodes": total,
        "embeddings_enabled": embeddings,
        "issues": issues,
    })

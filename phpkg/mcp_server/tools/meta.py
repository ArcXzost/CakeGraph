"""
Meta/status tools — graph stats, community listing, health check.

Tools: graph_stats, list_communities, health_check
"""

from __future__ import annotations

import os

from phpkg.db.queries import get_all_edge_counts, get_all_node_counts
from phpkg.mcp_server.formatters import format_response
from phpkg.mcp_server.server import get_server_conn, mcp


@mcp.tool()
def graph_stats(include_empty: bool = False) -> dict:
    """
    Statistics about the knowledge graph.

    Node and relationship counts per type, the cross-stack DbTable split, and
    when the graph was last indexed.

    Args:
        include_empty: Also list types with a count of zero.
    """
    conn = get_server_conn()
    nodes = get_all_node_counts(conn)
    edges = get_all_edge_counts(conn)

    if not include_empty:
        nodes = {k: v for k, v in nodes.items() if v}
        edges = {k: v for k, v in edges.items() if v}

    # Cross-stack split: the whole point of the shared DbTable node.
    tables: dict[str, int] = {}
    try:
        df = conn.execute(
            "MATCH (t:DbTable) RETURN "
            "count(t) AS total, "
            "count(CASE WHEN t.referenced_by_cake AND t.referenced_by_laravel "
            "THEN 1 END) AS shared, "
            "count(CASE WHEN t.referenced_by_cake AND NOT t.referenced_by_laravel "
            "THEN 1 END) AS cake_only, "
            "count(CASE WHEN t.referenced_by_laravel AND NOT t.referenced_by_cake "
            "THEN 1 END) AS laravel_only"
        ).get_as_df()
        if not df.empty:
            tables = {k: int(v) for k, v in df.iloc[0].to_dict().items()}
    except Exception:  # noqa: BLE001
        tables = {}

    from phpkg.db.generations import read_current_meta

    return format_response(
        {
            "total_nodes": sum(nodes.values()),
            "total_edges": sum(edges.values()),
            "node_counts": nodes,
            "edge_counts": edges,
            "db_tables": tables,
            "index": read_current_meta(),
            "embeddings_available": os.environ.get("NVIDIA_API_KEY") is not None,
        }
    )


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

    response = {"communities": communities, "count": len(communities)}
    if not communities:
        response["note"] = (
            "No communities detected. Community detection requires graspologic, "
            "which needs setuptools on Python 3.12 -- check the indexer output "
            "for 'No module named pkg_resources'."
        )
    return format_response(response)


@mcp.tool()
def health_check() -> dict:
    """
    Check the health of the cake-kg system.

    Verifies database connectivity, schema completeness, index freshness and
    whether the graph actually contains the relationships the traversal tools
    depend on. A connected-but-edgeless graph is the failure mode that matters:
    the tools return empty instead of erroring, which reads as "no results".
    """
    conn = get_server_conn()
    issues: list[str] = []

    try:
        conn.execute("RETURN 1")
        db_ok = True
    except Exception as e:  # noqa: BLE001
        db_ok = False
        issues.append(f"Database connection failed: {e}")

    # Schema completeness -- missing rel tables are silent killers.
    missing: dict[str, list[str]] = {"missing_nodes": [], "missing_rels": []}
    if db_ok:
        try:
            from phpkg.db.schema import verify_schema

            missing = verify_schema(conn)
            if missing["missing_rels"]:
                issues.append(
                    f"{len(missing['missing_rels'])} relationship tables missing: "
                    f"{', '.join(missing['missing_rels'][:5])}"
                    " -- traversal tools will return empty. Re-index."
                )
            if missing["missing_nodes"]:
                issues.append(
                    f"{len(missing['missing_nodes'])} node tables missing: "
                    f"{', '.join(missing['missing_nodes'][:5])}"
                )
        except Exception as e:  # noqa: BLE001
            issues.append(f"Schema verification failed: {e}")

    nodes = get_all_node_counts(conn) if db_ok else {}
    edges = get_all_edge_counts(conn) if db_ok else {}
    total_nodes = sum(nodes.values())
    total_edges = sum(edges.values())

    if db_ok and total_nodes == 0:
        issues.append("Graph is empty -- run 'phpkg index' first")
    elif db_ok and total_edges == 0:
        issues.append(
            "Graph has nodes but no relationships -- every traversal tool will "
            "return empty. This is the signature of a failed schema build."
        )

    # Key edges the flagship tools depend on.
    for rel, tool in (
        ("HAS_METHOD", "get_file / blast_radius"),
        ("CALLS_METHOD", "get_callers / get_callees"),
        ("READS_TABLE", "table_consumers / cross_stack_blast_radius"),
    ):
        if db_ok and edges.get(rel, 0) == 0:
            issues.append(f"{rel} is empty -- {tool} cannot return results")

    from phpkg.db.generations import read_current_meta

    meta = read_current_meta()

    return format_response(
        {
            "status": "healthy" if not issues else "degraded",
            "database": "connected" if db_ok else "disconnected",
            "total_nodes": total_nodes,
            "total_edges": total_edges,
            "schema": {
                "complete": not (missing["missing_nodes"] or missing["missing_rels"]),
                **missing,
            },
            "index": meta,
            "embeddings_enabled": os.environ.get("NVIDIA_API_KEY") is not None,
            "issues": issues,
        }
    )

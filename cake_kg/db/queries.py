"""
Common Cypher query templates for KuzuDB operations.

Used by both the indexer (writes) and MCP server (reads).
"""

from __future__ import annotations

from typing import Any

import kuzu


# ---------------------------------------------------------------------------
# Upsert (MERGE) helpers
# ---------------------------------------------------------------------------
def merge_node(
    conn: kuzu.Connection,
    node_type: str,
    node_id: str,
    properties: dict[str, Any],
) -> None:
    """
    MERGE a node by node_id. Creates if not exists, updates if exists.
    """
    set_clauses = ", ".join(f"n.{k} = ${k}" for k in properties if k != "node_id")
    params = {"node_id": node_id, **properties}

    query = f"MERGE (n:{node_type} {{node_id: $node_id}})"
    if set_clauses:
        query += f" SET {set_clauses}"

    conn.execute(query, params)


def merge_edge(
    conn: kuzu.Connection,
    rel_type: str,
    from_type: str,
    from_id: str,
    to_type: str,
    to_id: str,
    properties: dict[str, Any] | None = None,
) -> None:
    """
    MERGE a relationship. Creates if not exists.
    """
    props = properties or {}
    set_clause = ""
    if props:
        set_clause = " SET " + ", ".join(f"r.{k} = ${k}" for k in props)

    query = (
        f"MATCH (a:{from_type} {{node_id: $from_id}}), "
        f"(b:{to_type} {{node_id: $to_id}}) "
        f"MERGE (a)-[r:{rel_type}]->(b)"
        f"{set_clause}"
    )
    params = {"from_id": from_id, "to_id": to_id, **props}
    conn.execute(query, params)


# ---------------------------------------------------------------------------
# Lookup queries
# ---------------------------------------------------------------------------
def get_node_by_id(
    conn: kuzu.Connection,
    node_type: str,
    node_id: str,
) -> dict[str, Any] | None:
    """Fetch a single node by node_id."""
    result = conn.execute(
        f"MATCH (n:{node_type} {{node_id: $id}}) RETURN n.*",
        {"id": node_id},
    )
    rows = result.get_as_df()
    if rows.empty:
        return None
    return rows.iloc[0].to_dict()


def get_node_by_name(
    conn: kuzu.Connection,
    node_type: str,
    name: str,
) -> list[dict[str, Any]]:
    """Fetch nodes by name (may return multiple)."""
    result = conn.execute(
        f"MATCH (n:{node_type}) WHERE n.name = $name RETURN n.*",
        {"name": name},
    )
    return result.get_as_df().to_dict("records")


def get_node_by_fqn(
    conn: kuzu.Connection,
    node_type: str,
    fqn: str,
) -> dict[str, Any] | None:
    """Fetch a single node by fully-qualified name."""
    result = conn.execute(
        f"MATCH (n:{node_type}) WHERE n.fqn = $fqn RETURN n.*",
        {"fqn": fqn},
    )
    rows = result.get_as_df()
    if rows.empty:
        return None
    return rows.iloc[0].to_dict()


# ---------------------------------------------------------------------------
# Traversal queries
# ---------------------------------------------------------------------------
def get_outgoing(
    conn: kuzu.Connection,
    from_type: str,
    from_id: str,
    rel_type: str,
    to_type: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Get all outgoing neighbors of a specific relationship type."""
    result = conn.execute(
        f"MATCH (a:{from_type} {{node_id: $id}})-[:{rel_type}]->(b:{to_type}) "
        f"RETURN b.* LIMIT {limit}",
        {"id": from_id},
    )
    return result.get_as_df().to_dict("records")


def get_incoming(
    conn: kuzu.Connection,
    to_type: str,
    to_id: str,
    rel_type: str,
    from_type: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Get all incoming neighbors of a specific relationship type."""
    result = conn.execute(
        f"MATCH (a:{from_type})-[:{rel_type}]->(b:{to_type} {{node_id: $id}}) "
        f"RETURN a.* LIMIT {limit}",
        {"id": to_id},
    )
    return result.get_as_df().to_dict("records")


# ---------------------------------------------------------------------------
# Graph stats
# ---------------------------------------------------------------------------
def get_node_count(conn: kuzu.Connection, node_type: str) -> int:
    """Count nodes of a specific type."""
    result = conn.execute(f"MATCH (n:{node_type}) RETURN count(n) AS cnt")
    df = result.get_as_df()
    return int(df.iloc[0]["cnt"]) if not df.empty else 0


def get_all_node_counts(conn: kuzu.Connection) -> dict[str, int]:
    """Count nodes for all types."""
    types = [
        "File",
        "Controller",
        "Action",
        "OrmTable",
        "Entity",
        "Behavior",
        "Component",
        "Helper",
        "ViewTemplate",
        "Element",
        "Route",
        "Plugin",
        "Middleware",
        "Event",
        "Method",
        "Cell",
        "Command",
        "TestCase",
        "Community",
        "Model",
        "Shell",
        "Task",
    ]
    counts = {}
    for t in types:
        try:
            counts[t] = get_node_count(conn, t)
        except Exception:
            counts[t] = 0
    return counts

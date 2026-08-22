"""
Impact analysis tools — blast radius, dead code, coupling.

Tools: blast_radius, find_dead_code, coupling_analysis
"""

from __future__ import annotations

from cake_kg.mcp_server.server import mcp, get_server_conn
from cake_kg.mcp_server.formatters import format_response, format_node, format_error


@mcp.tool()
def blast_radius(
    symbol_name: str,
    node_type: str = "Method",
    max_depth: int = 3,
    max_nodes: int = 50,
) -> dict:
    """
    Analyze the blast radius of changing a code symbol.

    Shows all symbols that would be affected, grouped by depth:
      d=1: WILL BREAK (direct callers/importers)
      d=2: LIKELY AFFECTED (indirect)
      d=3: MAY NEED TESTING (transitive)

    Args:
        symbol_name: Name of the symbol to analyze.
        node_type: Type of the symbol.
        max_depth: Maximum traversal depth.
        max_nodes: Maximum nodes to return.
    """
    conn = get_server_conn()

    # Find the target node
    normalized_name = symbol_name.replace(".", "::")
    
    if node_type == "Action":
        parts = symbol_name.split("::")
        if len(parts) == 2:
            where_clause = "n.controller_fqn = $ctrl AND n.name = $action"
            params = {"ctrl": parts[0], "action": parts[1]}
        else:
            where_clause = "n.name = $name"
            params = {"name": symbol_name}
    else:
        where_clause = "(n.name = $name OR n.fqn = $name OR n.fqn = $normalized)"
        params = {"name": symbol_name, "normalized": normalized_name}

    result = conn.execute(
        f"MATCH (n:{node_type}) WHERE {where_clause} RETURN n.node_id AS id",
        params,
    )
    df = result.get_as_df()
    if df.empty:
        return format_error(f"No {node_type} named '{symbol_name}'")

    target_id = df.iloc[0]["id"]
    by_depth: dict[int, list] = {}
    visited = {target_id}
    current_ids = [target_id]

    for depth in range(1, max_depth + 1):
        if not current_ids:
            break

        id_list = ", ".join(f"'{nid}'" for nid in current_ids)
        try:
            hop_result = conn.execute(
                f"MATCH (dep)-[r]->(n) "
                f"WHERE n.node_id IN [{id_list}] "
                f"RETURN dep.node_id AS id, dep.name AS name, "
                f"type(r) AS rel_type LIMIT {max_nodes}",
            )
            hop_df = hop_result.get_as_df()
        except Exception:
            break

        level_nodes = []
        next_ids = []
        for _, row in hop_df.iterrows():
            dep_id = row["id"]
            if dep_id not in visited:
                visited.add(dep_id)
                next_ids.append(dep_id)
                level_nodes.append({
                    "node_id": dep_id,
                    "name": row.get("name", ""),
                    "relation": row.get("rel_type", ""),
                })

        if level_nodes:
            by_depth[depth] = level_nodes
        current_ids = next_ids

    total = sum(len(v) for v in by_depth.values())
    risk = "LOW" if total <= 3 else "MEDIUM" if total <= 10 else "HIGH"

    return format_response({
        "target": symbol_name,
        "risk": risk,
        "total_affected": total,
        "by_depth": {
            str(d): nodes for d, nodes in by_depth.items()
        },
    })


@mcp.tool()
def find_dead_code(node_type: str = "Method", limit: int = 50) -> dict:
    """
    Find potentially dead code — symbols with no incoming references.

    Args:
        node_type: Type of nodes to check (Method, Action, etc.)
        limit: Maximum results to return.
    """
    conn = get_server_conn()

    result = conn.execute(
        f"MATCH (n:{node_type}) "
        f"WHERE NOT EXISTS {{ MATCH ()-[]->(n) }} "
        f"RETURN n.node_id AS id, n.name AS name, "
        f"n.file_path AS file_path "
        f"LIMIT {limit}",
    )
    df = result.get_as_df()
    dead = [row.to_dict() for _, row in df.iterrows()]

    return format_response({
        "dead_code": dead,
        "count": len(dead),
        "node_type": node_type,
    })


@mcp.tool()
def coupling_analysis(node_type: str = "Controller", limit: int = 20) -> dict:
    """
    Analyze coupling between components.

    Shows which symbols have the most connections (high coupling).

    Args:
        node_type: Type of nodes to analyze.
        limit: Maximum results to return.
    """
    conn = get_server_conn()

    result = conn.execute(
        f"MATCH (n:{node_type})-[r]-(other) "
        f"RETURN n.name AS name, n.node_id AS id, count(r) AS connections "
        f"ORDER BY connections DESC "
        f"LIMIT {limit}",
    )
    df = result.get_as_df()
    coupling = [row.to_dict() for _, row in df.iterrows()]

    return format_response({
        "coupling": coupling,
        "node_type": node_type,
    })

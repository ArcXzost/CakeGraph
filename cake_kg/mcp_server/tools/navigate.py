"""
Navigation tools — traverse relationships in the knowledge graph.

Tools: get_callers, get_callees, get_dependencies, get_dependents, get_data_flow
"""

from __future__ import annotations

from cake_kg.mcp_server.formatters import (
    format_error,
    format_node,
    format_nodes,
    format_response,
)
from cake_kg.mcp_server.server import get_server_conn, mcp


@mcp.tool()
def get_callers(method_name: str, class_name: str = "") -> dict:
    """
    Find all methods that call this method.

    Args:
        method_name: Name of the method.
        class_name: Optional class name to disambiguate.
    """
    conn = get_server_conn()
    if class_name:
        fqn_filter = f"AND m.class_name = '{class_name}'"
        route_filter = f"AND a.controller_fqn = '{class_name}'"
    else:
        fqn_filter = ""
        route_filter = ""

    result = conn.execute(
        f"MATCH (caller:Method)-[:CALLS_METHOD]->(m:Method) "
        f"WHERE m.name = $name {fqn_filter} "
        f"RETURN caller.* LIMIT 50",
        {"name": method_name},
    )
    df = result.get_as_df()
    callers = [format_node(row.to_dict()) for _, row in df.iterrows()]

    routes_result = conn.execute(
        f"MATCH (a:Action)-[:HANDLES_ROUTE]->(r:Route) "
        f"WHERE a.name = $name {route_filter} "
        f"RETURN r.* LIMIT 50",
        {"name": method_name},
    )
    routes_df = routes_result.get_as_df()
    routes = [format_node(row.to_dict()) for _, row in routes_df.iterrows()]

    return format_response(
        {"callers": callers, "routes": routes, "count": len(callers) + len(routes)}
    )


@mcp.tool()
def get_callees(method_name: str, class_name: str = "") -> dict:
    """
    Find all methods called by this method.

    Args:
        method_name: Name of the method.
        class_name: Optional class name to disambiguate.
    """
    conn = get_server_conn()
    if class_name:
        fqn_filter = f"AND m.class_name = '{class_name}'"
    else:
        fqn_filter = ""

    result = conn.execute(
        f"MATCH (m:Method)-[:CALLS_METHOD]->(callee:Method) "
        f"WHERE m.name = $name {fqn_filter} "
        f"RETURN callee.* LIMIT 50",
        {"name": method_name},
    )
    df = result.get_as_df()
    callees = [format_node(row.to_dict()) for _, row in df.iterrows()]
    return format_response({"callees": callees, "count": len(callees)})


@mcp.tool()
def get_dependencies(symbol_name: str, node_type: str = "Controller") -> dict:
    """
    Find all symbols that this symbol depends on (outgoing edges).

    Args:
        symbol_name: Name of the symbol.
        node_type: Type of the symbol.
    """
    conn = get_server_conn()
    result = conn.execute(
        f"MATCH (n:{node_type})-[r]->(dep) "
        f"WHERE n.name = $name "
        f"RETURN type(r) AS rel_type, dep.node_id AS dep_id, "
        f"dep.name AS dep_name LIMIT 50",
        {"name": symbol_name},
    )
    df = result.get_as_df()
    deps = [row.to_dict() for _, row in df.iterrows()]
    return format_response({"dependencies": deps, "count": len(deps)})


@mcp.tool()
def get_dependents(symbol_name: str, node_type: str = "OrmTable") -> dict:
    """
    Find all symbols that depend on this symbol (incoming edges).

    Args:
        symbol_name: Name of the symbol.
        node_type: Type of the symbol.
    """
    conn = get_server_conn()
    result = conn.execute(
        f"MATCH (dep)-[r]->(n:{node_type}) "
        f"WHERE n.name = $name "
        f"RETURN type(r) AS rel_type, dep.node_id AS dep_id, "
        f"dep.name AS dep_name LIMIT 50",
        {"name": symbol_name},
    )
    df = result.get_as_df()
    deps = [row.to_dict() for _, row in df.iterrows()]
    return format_response({"dependents": deps, "count": len(deps)})


@mcp.tool()
def get_data_flow(
    start_symbol: str,
    start_type: str = "Action",
    max_depth: int = 5,
    max_nodes: int = 50,
) -> dict:
    """
    Follow the data flow from a starting symbol through the graph.

    This is the flagship navigation tool. Traces how data flows from
    a controller action through models, behaviors, events, and views.

    Args:
        start_symbol: Name of the starting symbol.
        start_type: Type of the starting symbol.
        max_depth: Maximum traversal depth.
        max_nodes: Maximum nodes to return.
    """
    conn = get_server_conn()

    # Find the starting node matching name or FQN
    normalized_name = start_symbol.replace(".", "::")
    
    if start_type == "Action":
        parts = start_symbol.split("::")
        if len(parts) == 2:
            where_clause = "n.controller_fqn = $ctrl AND n.name = $action"
            params = {"ctrl": parts[0], "action": parts[1]}
        else:
            where_clause = "n.name = $name"
            params = {"name": start_symbol}
    else:
        where_clause = "(n.name = $name OR n.fqn = $name OR n.fqn = $normalized)"
        params = {"name": start_symbol, "normalized": normalized_name}

    result = conn.execute(
        f"MATCH (n:{start_type}) WHERE {where_clause} RETURN n.node_id AS id",
        params,
    )
    df = result.get_as_df()
    if df.empty:
        suggestion = "Method" if start_type == "Action" else "Action"
        return format_error(
            f"No {start_type} named '{start_symbol}'. "
            f"Suggestions: Did you mean '{start_symbol}' with start_type='{suggestion}'? "
            f"Or verify the class exact method name without class prefixes if FQN fails."
        )

    start_id = df.iloc[0]["id"]

    # Multi-hop traversal
    flow_nodes = []
    flow_edges = []
    visited = {start_id}

    # Traverse outgoing relationships depth by depth
    current_ids = [start_id]
    for depth in range(max_depth):
        if not current_ids or len(flow_nodes) >= max_nodes:
            break

        id_list = ", ".join(f"'{nid}'" for nid in current_ids)
        try:
            hop_result = conn.execute(
                f"MATCH (a)-[r]->(b) "
                f"WHERE a.node_id IN [{id_list}] "
                f"RETURN a.node_id AS src, type(r) AS rel, "
                f"b.node_id AS dst, b.name AS dst_name "
                f"LIMIT {max_nodes}",
            )
            hop_df = hop_result.get_as_df()
        except Exception:
            break

        next_ids = []
        for _, row in hop_df.iterrows():
            dst_id = row["dst"]
            flow_edges.append(
                {
                    "from": row["src"],
                    "relation": row["rel"],
                    "to": dst_id,
                    "to_name": row.get("dst_name", ""),
                }
            )
            if dst_id not in visited:
                visited.add(dst_id)
                next_ids.append(dst_id)
                flow_nodes.append(
                    {
                        "node_id": dst_id,
                        "name": row.get("dst_name", ""),
                        "depth": depth + 1,
                    }
                )

        current_ids = next_ids

    return format_response(
        {
            "start": start_symbol,
            "start_type": start_type,
            "flow_nodes": flow_nodes[:max_nodes],
            "flow_edges": flow_edges[: max_nodes * 2],
            "depth_reached": min(max_depth, len(flow_nodes)),
        }
    )

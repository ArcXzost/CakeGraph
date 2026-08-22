"""
Lookup tools — direct node retrieval by ID, name, or FQN.

Tools: get_symbol, get_file, get_class_hierarchy
"""

from __future__ import annotations

from cake_kg.mcp_server.server import mcp, get_server_conn
from cake_kg.mcp_server.formatters import format_response, format_node, format_error
from cake_kg.db.queries import get_node_by_id, get_node_by_name, get_node_by_fqn


@mcp.tool()
def get_symbol(
    name: str,
    node_type: str = "Method",
    by: str = "name",
) -> dict:
    """
    Look up a code symbol by name, FQN, or node_id.

    Args:
        name: The symbol name, FQN, or node_id to look up.
        node_type: Node type to search (Method, Controller, OrmTable, etc.)
        by: Search field — 'name', 'fqn', or 'id'.
    """
    conn = get_server_conn()

    if by == "id":
        result = get_node_by_id(conn, node_type, name)
        if result:
            return format_response({"symbol": format_node(result)})
        return format_error(f"No {node_type} with id '{name}'")

    elif by == "fqn":
        result = get_node_by_fqn(conn, node_type, name)
        if result:
            return format_response({"symbol": format_node(result)})
        return format_error(f"No {node_type} with fqn '{name}'")

    else:
        results = get_node_by_name(conn, node_type, name)
        if results:
            return format_response({
                "symbols": [format_node(r) for r in results],
                "count": len(results),
            })
        return format_error(f"No {node_type} named '{name}'")


@mcp.tool()
def get_file(path: str) -> dict:
    """
    Look up a file node and all classes/symbols it defines.

    Args:
        path: File path (absolute or relative).
    """
    conn = get_server_conn()

    # Try both absolute and relative path match
    result = conn.execute(
        "MATCH (f:File) WHERE f.path = $path OR f.relative_path = $path "
        "RETURN f.*",
        {"path": path},
    )
    df = result.get_as_df()
    if df.empty:
        return format_error(f"No file found: {path}")

    file_info = format_node(df.iloc[0].to_dict())
    file_id = df.iloc[0].get("f.node_id", df.iloc[0].get("node_id", ""))

    file_path = file_info.get("path", "")
    # Get all symbols defined in this file
    symbols = []
    try:
        for t in ["Controller", "Model", "OrmTable", "Component", "Helper", "Behavior"]:
            sym_result = conn.execute(
                f"MATCH (c:{t}) WHERE c.file_path = $path RETURN c.* LIMIT 50",
                {"path": file_path},
            )
            sym_df = sym_result.get_as_df()
            symbols.extend([format_node(row.to_dict()) for _, row in sym_df.iterrows()])
    except Exception:
        pass

    return format_response({
        "file": file_info,
        "defines": symbols,
    })


@mcp.tool()
def get_class_hierarchy(class_name: str, node_type: str = "Controller") -> dict:
    """
    Get the inheritance hierarchy for a class.

    Args:
        class_name: Name of the class.
        node_type: Node type (Controller, OrmTable, etc.)
    """
    conn = get_server_conn()

    # Get the class node
    results = get_node_by_name(conn, node_type, class_name)
    if not results:
        return format_error(f"No {node_type} named '{class_name}'")

    node = results[0]
    node_id = node.get("node_id", node.get("n.node_id", ""))

    # Traverse EXTENDS chain upward
    ancestors = []
    current_node = node
    for _ in range(5):
        parent_name = current_node.get("parent_class") or current_node.get("n.parent_class")
        if not parent_name:
            break
        p_res = get_node_by_name(conn, node_type, parent_name)
        if not p_res:
            break
        current_node = p_res[0]
        ancestors.append(format_node(current_node))

    # Traverse EXTENDS chain downward
    descendants = []
    try:
        desc_result = conn.execute(
            f"MATCH (c:{node_type}) WHERE c.parent_class = $name RETURN c.*",
            {"name": node.get("name", class_name)},
        )
        desc_df = desc_result.get_as_df()
        descendants = [format_node(row.to_dict()) for _, row in desc_df.iterrows()]
    except Exception:
        pass

    return format_response({
        "class": format_node(node),
        "ancestors": ancestors,
        "descendants": descendants,
    })

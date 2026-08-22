"""
Semantic lookup tools — read what `phpkg summarize` generated.

Tools: describe_symbol, describe_module

These read fields the structural indexer never populates (Method.summary,
Module.description) plus module-level links computed live and mechanically
from existing edges. Both are empty/absent until `phpkg summarize` has run
for the relevant module -- these tools report that plainly rather than
failing, since "not summarized yet" is an expected, common state.
"""

from __future__ import annotations

from phpkg.mcp_server.server import mcp, get_server_conn
from phpkg.mcp_server.formatters import format_response, format_node, format_error
from phpkg.db.queries import get_node_by_id, get_node_by_name, get_node_by_fqn


@mcp.tool()
def describe_symbol(name: str, node_type: str = "Method", by: str = "name") -> dict:
    """
    The LLM-written one-sentence summary of what a method does and why --
    not just where it is. Populated by `phpkg summarize --module <name>`;
    empty until that has been run for the method's module.

    Args:
        name: The symbol name, FQN, or node_id to look up.
        node_type: Node type to search. Only Method carries a summary today.
        by: Search field — 'name', 'fqn', or 'id'.
    """
    conn = get_server_conn()

    if by == "id":
        result = get_node_by_id(conn, node_type, name)
        results = [result] if result else []
    elif by == "fqn":
        result = get_node_by_fqn(conn, node_type, name)
        results = [result] if result else []
    else:
        results = get_node_by_name(conn, node_type, name) or []

    if not results:
        return format_error(f"No {node_type} named '{name}'")

    symbols = []
    for r in results:
        node = format_node(r)
        symbols.append({
            "name": node.get("name"),
            "class_name": node.get("class_name"),
            "file_path": node.get("file_path"),
            "start_line": node.get("start_line"),
            "end_line": node.get("end_line"),
            "summary": node.get("summary") or None,
        })

    response = {"symbols": symbols, "count": len(symbols)}
    if not any(s["summary"] for s in symbols):
        response["hint"] = (
            "No summary yet for this symbol -- run "
            "`phpkg summarize <module-name>` to generate one."
        )
    return format_response(response)


@mcp.tool()
def describe_module(name: str) -> dict:
    """
    A module's LLM-written narrative (what it's responsible for, how it fits
    into the rest of the system) plus its cross-module links.

    The narrative comes from `phpkg summarize` and is empty until that has
    run for this module. The links (calls into other modules, shared DB
    tables) are computed live and mechanically from CALLS_METHOD/table-access
    edges the structural indexer already maintains -- no LLM, always current.

    Args:
        name: Module name, e.g. 'Modules/SchemeManagement' or 'CompanyManagement'.
    """
    conn = get_server_conn()

    df = conn.execute(
        "MATCH (mo:Module {name: $n}) RETURN mo.*", {"n": name}
    ).get_as_df()
    if df.empty:
        return format_error(f"No module named '{name}'")
    module = format_node(df.iloc[0].to_dict())

    from phpkg.indexer.summarize import compute_module_links

    links = compute_module_links(conn, name)

    response = {
        "module": {"name": module.get("name"), "path": module.get("path"), "stack": module.get("stack")},
        "description": module.get("description") or None,
        "calls_out": links.calls_out,
        "shares_tables": links.shares_tables,
    }
    if not response["description"]:
        response["hint"] = (
            "No narrative yet for this module -- run "
            "`phpkg summarize <module-name>` to generate one."
        )
    return format_response(response)

"""
Lookup tools — direct node retrieval by ID, name, or FQN.

Tools: get_symbol, get_file, get_class_hierarchy
"""

from __future__ import annotations

from phpkg.mcp_server.server import mcp, get_server_conn
from phpkg.mcp_server.formatters import format_response, format_node, format_error
from phpkg.db.queries import get_node_by_id, get_node_by_name, get_node_by_fqn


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


CLASS_LABELS = (
    "Controller", "Model", "OrmTable", "Component", "Helper", "Behavior",
    "Shell", "Task", "TestCase",
    "LaravelController", "LaravelModel", "Repository", "Service",
    "ServiceProvider", "FormRequest", "Observer", "ArtisanCommand",
    "LaravelMiddleware",
)


@mcp.tool()
def get_file(path: str, limit: int = 400) -> dict:
    """
    A file's classes AND its methods with line ranges -- the cheap alternative
    to reading the file.

    This is the highest-leverage lookup in this codebase. The biggest files here
    are 18k-34k lines (UsersController.php ~213k tokens, OrderRepository.php
    ~447k tokens), so reading one to find a method can blow an entire context
    window. The method index for the same file costs a few thousand tokens, and
    the returned start_line/end_line let you Read only the method you need.

    Args:
        path: File path, absolute or repo-relative
            (e.g. 'app/Controller/UsersController.php').
        limit: Maximum methods to return (default 400).
    """
    conn = get_server_conn()

    result = conn.execute(
        "MATCH (f:File) WHERE f.path = $path OR f.relative_path = $path "
        "RETURN f.*",
        {"path": path},
    )
    df = result.get_as_df()

    if df.empty:
        # Path conventions differ per stack: CakePHP File nodes store absolute
        # paths, Laravel ones store paths relative to app/laravel. So a
        # project-relative path a caller naturally has (from a stack trace or
        # `git status`) matches neither -- 'app/Model/User.php' is *shorter*
        # than the stored absolute path, while
        # 'app/laravel/app/.../OrderRepository.php' is *longer* than the stored
        # relative one. Match on basename, then reconcile in either direction.
        want = path.replace("\\", "/").lstrip("/")
        basename = want.rsplit("/", 1)[-1]
        cand = conn.execute(
            "MATCH (f:File) WHERE f.relative_path ENDS WITH $b RETURN f.* LIMIT 50",
            {"b": "/" + basename},
        ).get_as_df()
        if cand.empty:
            cand = conn.execute(
                "MATCH (f:File) WHERE f.relative_path = $b RETURN f.* LIMIT 50",
                {"b": basename},
            ).get_as_df()

        if not cand.empty:
            def _score(row) -> tuple[int, int]:
                stored_rel = str(row.get("f.relative_path", "")).replace("\\", "/")
                stored_abs = str(row.get("f.path", "")).replace("\\", "/")
                exact = (
                    want.endswith(stored_rel)
                    or stored_rel.endswith(want)
                    or stored_abs.endswith(want)
                )
                # Prefer a real containment match, then the least-nested path.
                return (0 if exact else 1, len(stored_rel))

            best = min(
                (row for _, row in cand.iterrows()), key=_score, default=None
            )
            if best is not None:
                df = cand.loc[[best.name]]

    if df.empty:
        return format_error(
            f"No file found: {path}. Tried exact and suffix match. CakePHP files "
            f"are stored absolute, Laravel files relative to app/laravel -- a "
            f"bare 'app/Controller/Foo.php' or "
            f"'app/TransactionManagement/Repositories/Foo.php' should match. If "
            f"the file is new, the graph may need reindexing (check "
            f"health_check's index age)."
        )

    file_info = format_node(df.iloc[0].to_dict())
    file_path = file_info.get("path", "")

    classes: list[dict] = []
    for label in CLASS_LABELS:
        # Only Controller/LaravelController/LaravelModel declare parent_class;
        # selecting it unconditionally raises a Binder exception on every other
        # label, which an over-broad `except: continue` would silently turn into
        # "this file defines no classes".
        for projection in (
            "c.name AS name, c.fqn AS fqn, c.parent_class AS parent_class",
            "c.name AS name, c.fqn AS fqn",
        ):
            try:
                sym_df = conn.execute(
                    f"MATCH (c:{label}) WHERE c.file_path = $path "
                    f"RETURN {projection}",
                    {"path": file_path},
                ).get_as_df()
            except Exception:  # noqa: BLE001
                continue  # try the narrower projection, or move on
            for _, row in sym_df.iterrows():
                classes.append({"kind": label, **format_node(row.to_dict())})
            break

    # Methods, ordered by position so the result reads like a file outline.
    # docblock is deliberately excluded -- it is the single biggest token sink
    # and is rarely what the caller is after at this stage.
    methods: list[dict] = []
    try:
        m_df = conn.execute(
            "MATCH (m:Method) WHERE m.file_path = $path "
            "RETURN m.name AS name, m.class_name AS class_name, "
            "m.visibility AS visibility, m.start_line AS start_line, "
            "m.end_line AS end_line "
            "ORDER BY m.start_line LIMIT " + str(limit),
            {"path": file_path},
        ).get_as_df()
        rows = [row.to_dict() for _, row in m_df.iterrows()]
        # Drop redundant fields -- at ~290 methods for the biggest files, the
        # repeated keys dominate the response. class_name is noise when the file
        # declares a single class, and `public` is the overwhelming default.
        single_class = len({r.get("class_name") for r in rows}) <= 1
        for r in rows:
            if single_class:
                r.pop("class_name", None)
            if r.get("visibility") == "public":
                r.pop("visibility", None)
        methods = rows
    except Exception:  # noqa: BLE001
        methods = []

    # Controller actions (public, routable) are worth calling out separately.
    actions: list[dict] = []
    try:
        a_df = conn.execute(
            "MATCH (c:Controller)-[:HAS_ACTION]->(a:Action) "
            "WHERE c.file_path = $path "
            "RETURN a.name AS name, a.route_path AS route_path LIMIT " + str(limit),
            {"path": file_path},
        ).get_as_df()
        actions = [row.to_dict() for _, row in a_df.iterrows()]
    except Exception:  # noqa: BLE001
        actions = []

    response = {
        "file": file_info,
        "defines": classes,
        "methods": methods,
        "method_count": len(methods),
    }
    if actions:
        response["actions"] = actions
    if len(methods) >= limit:
        response["note"] = (
            f"method list truncated at {limit}; raise `limit` for the rest"
        )
    if methods:
        response["hint"] = (
            "Read only what you need: Read(file, offset=start_line, "
            "limit=end_line-start_line+1) instead of the whole file."
        )
    return format_response(response, max_nodes=max(limit, 50))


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

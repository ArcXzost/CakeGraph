"""
CakePHP-specific tools — framework-aware queries.

Tools: get_controller_action, get_model_associations, get_route_handler,
       get_template_vars, get_behaviors, get_plugin_namespace
"""

from __future__ import annotations

from phpkg.mcp_server.server import mcp, get_server_conn
from phpkg.mcp_server.formatters import format_response, format_node, format_error


@mcp.tool()
def get_controller_action(
    controller: str,
    action: str = "",
) -> dict:
    """
    Get a controller and optionally a specific action with all its bindings.

    Args:
        controller: Controller name (e.g. 'ArticlesController').
        action: Optional action name (e.g. 'index').
    """
    conn = get_server_conn()

    # Find controller
    result = conn.execute(
        "MATCH (c:Controller) WHERE c.name = $name RETURN c.*",
        {"name": controller},
    )
    df = result.get_as_df()
    if df.empty:
        return format_error(f"Controller '{controller}' not found")

    ctrl = format_node(df.iloc[0].to_dict())
    ctrl_id = df.iloc[0].get("c.node_id", "")

    # Get actions
    if action:
        act_result = conn.execute(
            "MATCH (c:Controller {node_id: $id})-[:HAS_ACTION]->(a:Action) "
            "WHERE a.name = $action RETURN a.*",
            {"id": ctrl_id, "action": action},
        )
    else:
        act_result = conn.execute(
            "MATCH (c:Controller {node_id: $id})-[:HAS_ACTION]->(a:Action) "
            "RETURN a.* LIMIT 50",
            {"id": ctrl_id},
        )

    act_df = act_result.get_as_df()
    actions = [format_node(row.to_dict()) for _, row in act_df.iterrows()]

    # Get components
    comp_result = conn.execute(
        "MATCH (c:Controller {node_id: $id})-[:USES_COMPONENT]->(comp:Component) "
        "RETURN comp.name AS name",
        {"id": ctrl_id},
    )
    comp_df = comp_result.get_as_df()
    components = comp_df["name"].tolist() if not comp_df.empty else []

    return format_response({
        "controller": ctrl,
        "actions": actions,
        "components": components,
    })


@mcp.tool()
def get_model_associations(model_name: str) -> dict:
    """
    Get all ORM associations for a Table model.

    Args:
        model_name: Table class name (e.g. 'ArticlesTable').
    """
    conn = get_server_conn()

    # CakePHP 2 models are stored as Model nodes, CakePHP 3+ as OrmTable. The
    # HAS_ASSOCIATION table accepts both, and resolve_v2_associations has always
    # written the CakePHP 2 edges -- querying only OrmTable is what produced the
    # bogus "associations are not supported for CakePHP 2" message.
    assocs: list[dict] = []
    reverse: list[dict] = []
    for label in ("Model", "OrmTable"):
        try:
            df = conn.execute(
                f"MATCH (t:{label})-[r:HAS_ASSOCIATION]->(target) "
                f"WHERE t.name = $name "
                f"RETURN target.name AS target, label(target) AS target_kind, "
                f"r.association_type AS type, r.foreign_key AS foreign_key, "
                f"r.join_table AS join_table",
                {"name": model_name},
            ).get_as_df()
            assocs.extend(row.to_dict() for _, row in df.iterrows())

            rev_df = conn.execute(
                f"MATCH (source)-[r:HAS_ASSOCIATION]->(t:{label}) "
                f"WHERE t.name = $name "
                f"RETURN source.name AS source, label(source) AS source_kind, "
                f"r.association_type AS type, r.foreign_key AS foreign_key",
                {"name": model_name},
            ).get_as_df()
            reverse.extend(row.to_dict() for _, row in rev_df.iterrows())
        except Exception:  # noqa: BLE001,S112
            continue

    if not assocs and not reverse:
        return format_error(
            f"No associations found for '{model_name}'. Verify the model name "
            f"with search_by_type('Model')."
        )

    return format_response({
        "model": model_name,
        "associations": assocs,
        "reverse_associations": reverse,
    })


@mcp.tool()
def get_route_handler(route_path: str) -> dict:
    """
    Find the controller action that handles a specific route.

    Args:
        route_path: URL path (e.g. '/articles/view').
    """
    conn = get_server_conn()

    result = conn.execute(
        "MATCH (a:Action)-[:HANDLES_ROUTE]->(r:Route) "
        "WHERE r.path = $path "
        "RETURN r.path AS route, r.http_method AS method, "
        "a.name AS action, a.controller_fqn AS controller",
        {"path": route_path},
    )
    df = result.get_as_df()
    if df.empty:
        return format_error(f"No handler for route '{route_path}'")

    handlers = [row.to_dict() for _, row in df.iterrows()]
    return format_response({"route": route_path, "handlers": handlers})


@mcp.tool()
def get_template_vars(controller: str, action: str) -> dict:
    """
    Get the template variables set by a controller action.

    Args:
        controller: Controller name.
        action: Action name.
    """
    conn = get_server_conn()

    result = conn.execute(
        "MATCH (c:Controller {name: $ctrl})-[:HAS_ACTION]->(a:Action {name: $action}) "
        "-[:RENDERS_TEMPLATE]->(t:ViewTemplate) "
        "RETURN a.name AS action, t.path AS template, "
        "t.template_vars AS vars, t.helpers_used AS helpers",
        {"ctrl": controller, "action": action},
    )
    df = result.get_as_df()
    if df.empty:
        return format_error(
            f"No template binding for {controller}::{action}"
        )

    info = df.iloc[0].to_dict()
    return format_response({
        "action": info.get("action", action),
        "template": info.get("template", ""),
        "variables": info.get("vars", []),
        "helpers": info.get("helpers", []),
    })


@mcp.tool()
def get_behaviors(model_name: str) -> dict:
    """
    Get all behaviors attached to a Table model.

    Args:
        model_name: Table class name.
    """
    conn = get_server_conn()

    behaviors: list[dict] = []
    for label in ("Model", "OrmTable"):
        for rel in ("USES_BEHAVIOR", "USES_BEHAVIOR_ARRAY"):
            try:
                df = conn.execute(
                    f"MATCH (t:{label} {{name: $name}})-[:{rel}]->(b:Behavior) "
                    f"RETURN b.name AS name, b.fqn AS fqn, b.file_path AS file_path",
                    {"name": model_name},
                ).get_as_df()
                behaviors.extend(row.to_dict() for _, row in df.iterrows())
            except Exception:  # noqa: BLE001,S112
                continue

    return format_response({"model": model_name, "behaviors": behaviors})


@mcp.tool()
def get_plugin_namespace(plugin_name: str) -> dict:
    """
    Get all symbols within a plugin namespace.

    Args:
        plugin_name: Plugin name (e.g. 'DebugKit').
    """
    conn = get_server_conn()

    result = conn.execute(
        "MATCH (n)-[:BELONGS_TO_PLUGIN]->(p:Plugin {name: $name}) "
        "RETURN n.node_id AS id, n.name AS name LIMIT 50",
        {"name": plugin_name},
    )
    df = result.get_as_df()
    symbols = [row.to_dict() for _, row in df.iterrows()]

    # Get plugin info
    plugin_result = conn.execute(
        "MATCH (p:Plugin {name: $name}) RETURN p.*",
        {"name": plugin_name},
    )
    plugin_df = plugin_result.get_as_df()
    plugin_info = (
        format_node(plugin_df.iloc[0].to_dict()) if not plugin_df.empty else {}
    )

    return format_response({
        "plugin": plugin_info,
        "symbols": symbols,
        "count": len(symbols),
    })

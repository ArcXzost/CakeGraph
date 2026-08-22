"""
Laravel-specific MCP tools.

Separate from the CakePHP tools because the two stacks answer structural
questions through different edges. "What handles this URL?" is a convention
lookup in CakePHP and an explicit registration chain
(ServiceProvider -> RouteFile -> LaravelRoute -> Method) in Laravel. "What are
this class's dependencies?" is `$components`/`$uses` in CakePHP and
`app(X::class)` container resolution in Laravel -- 11,432 sites here.

Tools: laravel_route_handler, laravel_controller, laravel_repository,
       laravel_model, laravel_container_consumers, laravel_module,
       laravel_search
"""

from __future__ import annotations

from phpkg.mcp_server.formatters import format_error, format_response
from phpkg.mcp_server.server import get_server_conn, mcp


def _rows(conn, cypher: str, params: dict | None = None) -> list[dict]:
    df = conn.execute(cypher, params or {}).get_as_df()
    return [r.to_dict() for _, r in df.iterrows()]


@mcp.tool()
def laravel_route_handler(uri: str, exact: bool = False, limit: int = 20) -> dict:
    """
    Find the controller method that handles a Laravel URL.

    Resolves the full chain: route file -> route -> controller method. Route
    actions in this codebase use the legacy 'Controller@method' string form, so
    the resolution carries a confidence (1.0 when the short class name is
    unambiguous).

    Args:
        uri: URL path, e.g. '/edit/{id}' or a substring like 'unapproved'.
        exact: Match the URI exactly instead of by substring.
        limit: Maximum results.
    """
    conn = get_server_conn()
    predicate = "r.uri = $u" if exact else "r.uri CONTAINS $u"
    rows = _rows(
        conn,
        f"MATCH (rf:RouteFile)-[:DECLARES_ROUTE]->(r:LaravelRoute) "
        f"OPTIONAL MATCH (r)-[e:ROUTE_TO_ACTION]->(m:Method) "
        f"WHERE {predicate} "
        f"RETURN r.uri AS uri, r.http_methods AS verbs, r.route_name AS route_name, "
        f"r.middleware AS middleware, r.is_closure AS is_closure, "
        f"rf.name AS route_file, m.class_name AS controller, m.name AS action, "
        f"m.file_path AS file, m.start_line AS line, e.confidence AS confidence "
        f"LIMIT {limit}",
        {"u": uri},
    )
    if not rows:
        return format_error(f"No Laravel route matching '{uri}'")
    return format_response({"routes": rows, "count": len(rows)})


@mcp.tool()
def laravel_controller(name: str, limit: int = 60) -> dict:
    """
    A Laravel controller with its actions, routes and injected dependencies.

    Args:
        name: Controller class name, e.g. 'OutletController'.
        limit: Maximum methods to return.
    """
    conn = get_server_conn()
    found = _rows(
        conn,
        "MATCH (c:LaravelController) WHERE c.name = $n OR c.fqn = $n "
        "RETURN c.name AS name, c.fqn AS fqn, c.file_path AS file, "
        "c.namespace AS ns, c.module AS module, c.parent_class AS parent LIMIT 1",
        {"n": name},
    )
    if not found:
        return format_error(f"No LaravelController named '{name}'")

    methods = _rows(
        conn,
        "MATCH (c:LaravelController)-[:HAS_METHOD]->(m:Method) WHERE c.name = $n "
        "RETURN m.name AS method, m.visibility AS visibility, "
        "m.start_line AS start_line, m.end_line AS end_line "
        "ORDER BY m.start_line LIMIT " + str(limit),
        {"n": name},
    )
    routes = _rows(
        conn,
        "MATCH (r:LaravelRoute)-[:ROUTE_TO_ACTION]->(m:Method)<-[:HAS_METHOD]-"
        "(c:LaravelController) WHERE c.name = $n "
        "RETURN r.uri AS uri, r.http_methods AS verbs, m.name AS action "
        "LIMIT " + str(limit),
        {"n": name},
    )
    deps = _rows(
        conn,
        "MATCH (c:LaravelController)-[e:INJECTS]->(d) WHERE c.name = $n "
        "RETURN d.name AS name, label(d) AS kind, e.param_name AS param",
        {"n": name},
    )
    resolved = _rows(
        conn,
        "MATCH (c:LaravelController)-[:HAS_METHOD]->(m:Method)"
        "-[e:RESOLVES_FROM_CONTAINER]->(d) WHERE c.name = $n "
        "RETURN DISTINCT d.name AS name, label(d) AS kind, e.via AS via "
        "LIMIT " + str(limit),
        {"n": name},
    )
    return format_response(
        {
            "controller": found[0],
            "methods": methods,
            "routes": routes,
            "injected": deps,
            "resolved_from_container": resolved,
        }
    )


@mcp.tool()
def laravel_repository(name: str, limit: int = 60) -> dict:
    """
    A Laravel repository: the tables it touches and who depends on it.

    Repositories are where this codebase's logic lives (705 of them), so this
    is usually the most informative Laravel lookup.

    Args:
        name: Repository class name, e.g. 'OrderRepository'.
        limit: Maximum results per section.
    """
    conn = get_server_conn()
    found = _rows(
        conn,
        "MATCH (r:Repository) WHERE r.name = $n OR r.fqn = $n "
        "RETURN r.name AS name, r.fqn AS fqn, r.file_path AS file, "
        "r.module AS module LIMIT 1",
        {"n": name},
    )
    if not found:
        return format_error(f"No Repository named '{name}'")

    reads = _rows(
        conn,
        "MATCH (r:Repository)-[:HAS_METHOD]->(m:Method)-[e:READS_TABLE]->(t:DbTable) "
        "WHERE r.name = $n RETURN DISTINCT t.name AS tbl, e.via AS via "
        "LIMIT " + str(limit),
        {"n": name},
    )
    writes = _rows(
        conn,
        "MATCH (r:Repository)-[:HAS_METHOD]->(m:Method)-[e:WRITES_TABLE]->(t:DbTable) "
        "WHERE r.name = $n RETURN DISTINCT t.name AS tbl, e.via AS via "
        "LIMIT " + str(limit),
        {"n": name},
    )
    consumers = _rows(
        conn,
        "MATCH (m:Method)-[e:RESOLVES_FROM_CONTAINER]->(r:Repository) WHERE r.name = $n "
        "RETURN DISTINCT m.class_name AS cls, m.name AS method, e.via AS via "
        "LIMIT " + str(limit),
        {"n": name},
    )
    callers = _rows(
        conn,
        "MATCH (caller:Method)-[:CALLS_METHOD]->(m:Method)<-[:HAS_METHOD]-(r:Repository) "
        "WHERE r.name = $n "
        "RETURN DISTINCT caller.class_name AS caller_class, caller.name AS caller, "
        "m.name AS callee LIMIT " + str(limit),
        {"n": name},
    )
    methods = _rows(
        conn,
        "MATCH (r:Repository)-[:HAS_METHOD]->(m:Method) WHERE r.name = $n "
        "RETURN m.name AS method, m.start_line AS start_line, m.end_line AS end_line "
        "ORDER BY m.start_line LIMIT " + str(limit),
        {"n": name},
    )
    return format_response(
        {
            "repository": found[0],
            "methods": methods,
            "reads_tables": reads,
            "writes_tables": writes,
            "resolved_by": consumers,
            "callers": callers,
        }
    )


@mcp.tool()
def laravel_model(name: str, limit: int = 40) -> dict:
    """
    A Laravel Eloquent model: its physical table, metadata and relations.

    Note this codebase's models are thin table mappers -- 720 of 729 declare
    `$table` and only 97 Eloquent relations exist in total, so `reads_tables`
    on the repositories is usually more informative than relations here.

    Args:
        name: Model class name, e.g. 'Outlet'.
        limit: Maximum results per section.
    """
    conn = get_server_conn()
    found = _rows(
        conn,
        "MATCH (m:LaravelModel) WHERE m.name = $n OR m.fqn = $n "
        "RETURN m.name AS name, m.fqn AS fqn, m.file_path AS file, "
        "m.db_table_name AS tbl, m.primary_key AS pk, m.timestamps AS timestamps, "
        "m.module AS module LIMIT 1",
        {"n": name},
    )
    if not found:
        return format_error(f"No LaravelModel named '{name}'")

    relations = _rows(
        conn,
        "MATCH (a:LaravelModel)-[e:HAS_RELATION]->(b:LaravelModel) WHERE a.name = $n "
        "RETURN e.relation_type AS kind, b.name AS target, "
        "e.foreign_key AS fk LIMIT " + str(limit),
        {"n": name},
    )
    used_by = _rows(
        conn,
        "MATCH (c)-[e:INJECTS]->(m:LaravelModel) WHERE m.name = $n "
        "RETURN c.name AS name, label(c) AS kind, e.param_name AS param "
        "LIMIT " + str(limit),
        {"n": name},
    )
    return format_response(
        {
            "model": found[0],
            "relations": relations,
            "injected_into": used_by,
            "hint": (
                "Use table_consumers(model.tbl) to see the CakePHP side of the "
                "same physical table."
            ),
        }
    )


@mcp.tool()
def laravel_container_consumers(class_name: str, limit: int = 50) -> dict:
    """
    Who pulls this class out of the service container.

    `app(Foo::class)` / `resolve(Foo::class)` is the dominant dependency
    mechanism in this codebase (11,432 sites), so this is the Laravel
    equivalent of "find callers". Edges are de-duplicated per (method, target),
    not per call site.

    Args:
        class_name: Service/Repository/Model class name.
        limit: Maximum results.
    """
    conn = get_server_conn()
    rows = _rows(
        conn,
        "MATCH (m:Method)-[e:RESOLVES_FROM_CONTAINER]->(d) WHERE d.name = $n "
        "RETURN m.class_name AS cls, m.name AS method, m.file_path AS file, "
        "m.start_line AS line, label(d) AS target_kind, e.via AS via "
        "ORDER BY m.class_name LIMIT " + str(limit),
        {"n": class_name},
    )
    injected = _rows(
        conn,
        "MATCH (c)-[e:INJECTS]->(d) WHERE d.name = $n "
        "RETURN c.name AS cls, label(c) AS kind, e.param_name AS param "
        "LIMIT " + str(limit),
        {"n": class_name},
    )
    if not rows and not injected:
        return format_error(
            f"Nothing resolves or injects '{class_name}'. "
            f"It may be unused, or referenced only by a string container key."
        )
    return format_response(
        {
            "target": class_name,
            "resolved_by": rows,
            "injected_into": injected,
            "count": len(rows) + len(injected),
        }
    )


@mcp.tool()
def laravel_module(name: str = "", limit: int = 80) -> dict:
    """
    Contents of a Laravel domain module, or the list of modules.

    Modules are the top-level domain directories (CompanyManagement,
    TransactionManagement, Modules/SchemeManagement, ...).

    Args:
        name: Module name. Empty lists all modules with their sizes.
        limit: Maximum members to return.
    """
    conn = get_server_conn()
    if not name:
        rows = _rows(
            conn,
            "MATCH (x)-[:IN_MODULE]->(mo:Module) "
            "RETURN mo.name AS module, count(x) AS members "
            "ORDER BY members DESC LIMIT " + str(limit),
        )
        return format_response({"modules": rows, "count": len(rows)})

    rows = _rows(
        conn,
        "MATCH (x)-[:IN_MODULE]->(mo:Module) WHERE mo.name = $n "
        "RETURN x.name AS name, label(x) AS kind, x.file_path AS file "
        "ORDER BY kind, name LIMIT " + str(limit),
        {"n": name},
    )
    if not rows:
        return format_error(f"No module named '{name}'. Call laravel_module() to list.")
    return format_response({"module": name, "members": rows, "count": len(rows)})


@mcp.tool()
def laravel_search(query: str, kind: str = "", limit: int = 25) -> dict:
    """
    Search Laravel symbols by substring, optionally filtered by kind.

    Args:
        query: Substring to match against names.
        kind: Optional label filter -- LaravelController, LaravelModel,
            Repository, Service, ServiceProvider, FormRequest, Observer.
        limit: Maximum results.
    """
    conn = get_server_conn()
    labels = (
        [kind]
        if kind
        else [
            "LaravelController", "LaravelModel", "Repository", "Service",
            "ServiceProvider", "FormRequest", "Observer", "ArtisanCommand",
        ]
    )
    results: list[dict] = []
    for label in labels:
        try:
            for r in _rows(
                conn,
                f"MATCH (n:{label}) WHERE n.name CONTAINS $q "
                f"RETURN n.name AS name, n.fqn AS fqn, n.file_path AS file "
                f"LIMIT {limit}",
                {"q": query},
            ):
                results.append({"kind": label, **r})
        except Exception:  # noqa: BLE001,S112
            continue
        if len(results) >= limit:
            break
    if not results:
        return format_error(f"No Laravel symbol matching '{query}'")
    return format_response({"results": results[:limit], "count": len(results[:limit])})

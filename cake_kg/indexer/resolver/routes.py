"""
Convention-based Route Mapper.

Maps CakePHP controllers and actions to URL routes following
CakePHP routing conventions. Also parses explicit route definitions
from routes.php config files.
"""

from __future__ import annotations

import re
from typing import Any

from cake_kg.indexer.parser import (
    Node,
    find_nodes_by_type,
    get_node_text,
    extract_method_calls,
)
from cake_kg.indexer.resolver.inflector import Inflector
from cake_kg.models.nodes import make_node_id, RouteNode
from cake_kg.models.edges import HandlesRouteEdge

_inflector = Inflector()


def convention_route(
    controller_name: str,
    action_name: str,
    prefix: str = "",
    plugin: str = "",
) -> str:
    """
    Generate the convention-based URL path for a controller action.

    e.g. ArticlesController::index → /articles
         ArticlesController::view → /articles/view
         Admin/ArticlesController::index → /admin/articles
    """
    # Strip 'Controller' suffix
    base = controller_name.replace("Controller", "")
    # Convert to URL segment (underscore then dasherize)
    segment = _inflector.underscore(base).replace("_", "-")

    parts = []
    if plugin:
        parts.append(plugin.lower().replace("_", "-"))
    if prefix:
        parts.append(prefix.lower())
    parts.append(segment)

    path = "/" + "/".join(parts)

    # "index" action maps to the base path
    if action_name != "index":
        path += f"/{action_name.replace('_', '-')}"

    return path


def resolve_convention_routes(
    controller_name: str,
    action_names: list[str],
    prefix: str = "",
    plugin: str = "",
) -> list[tuple[RouteNode, HandlesRouteEdge]]:
    """
    Generate convention-based route nodes and edges for a controller's actions.
    """
    results = []
    for action_name in action_names:
        route_path = convention_route(
            controller_name, action_name, prefix, plugin
        )

        route = RouteNode(
            path=route_path,
            http_method="GET",
            controller=controller_name,
            action=action_name,
            plugin=plugin,
            prefix=prefix,
            is_convention=True,
        )
        route.compute_id(route_path)

        action_fqn = f"{controller_name}::{action_name}"
        edge = HandlesRouteEdge(
            from_id=make_node_id("Action", action_fqn),
            to_id=route.node_id,
        )

        results.append((route, edge))
    return results


def parse_routes_file(root: Node) -> list[RouteNode]:
    """
    Parse explicit route definitions from a routes.php file.

    Looks for patterns like:
        $routes->connect('/articles', ['controller' => 'Articles', 'action' => 'index'])
        $builder->connect('/posts/:id', ['controller' => 'Posts', 'action' => 'view'])
        $routes->scope('/admin', function ($builder) { ... })
    """
    routes = []

    # Find connect() calls
    calls = extract_method_calls(root)
    for call in calls:
        if call["method"] != "connect":
            continue

        args = call.get("arguments", [])
        if len(args) < 2:
            continue

        # First arg is the URL pattern
        path = args[0].strip("'\"")

        # Second arg is the route options array
        config_str = args[1]
        controller = ""
        action = "index"

        ctrl_match = re.search(
            r"['\"]controller['\"]\s*=>\s*['\"](\w+)['\"]",
            config_str,
        )
        if ctrl_match:
            controller = ctrl_match.group(1)

        action_match = re.search(
            r"['\"]action['\"]\s*=>\s*['\"](\w+)['\"]",
            config_str,
        )
        if action_match:
            action = action_match.group(1)

        if controller:
            route = RouteNode(
                path=path,
                http_method="GET",
                controller=controller + "Controller",
                action=action,
                is_convention=False,
            )
            route.compute_id(path)
            routes.append(route)

    return routes

"""
CakePHP 2 Route Resolver.

Parses CakePHP 2's Router::connect() syntax from app/Config/routes.php:

    Router::connect('/path', array('controller' => 'ctrl', 'action' => 'act'));
    Router::connect('/path/:id', array('controller' => 'ctrl', 'action' => 'view'), array('id' => '[0-9]+'));
    Router::connectNamed('/named_params');

Also handles prefix routing:
    Router::connect('/admin/:controller/:action', array('prefix' => 'admin'));
"""

from __future__ import annotations

import re
from typing import Any

from cake_kg.indexer.parser import (
    Node,
    find_nodes_by_type,
    get_node_text,
)
from cake_kg.indexer.parser import (
    Node as ParserNode,
)
from cake_kg.models.edges import HandlesRouteEdge
from cake_kg.models.nodes import RouteNode, make_node_id


def parse_v2_routes_file(
    content: str,
) -> list[tuple[RouteNode, HandlesRouteEdge | None]]:
    """
    Parse CakePHP 2 route definitions from a routes.php config file.

    Returns list of (RouteNode, HandlesRouteEdge or None) tuples.
    The edge may be None if the target controller/action doesn't exist.
    """
    results: list[tuple[RouteNode, HandlesRouteEdge | None]] = []

    # Pattern: Router::connect('/path', array('controller' => 'x', 'action' => 'y'))
    # Also: Router::connect('/path/:id', ['controller' => 'x', 'action' => 'y'])
    # Also: Router::connect('/', array('controller' => 'x', 'action' => 'y'), array(...))
    connect_pattern = re.compile(
        r"Router\s*::\s*connect\s*\(\s*"
        r"['\"]([^'\"]+)['\"]\s*,\s*"
        r"([^)]+)\)",
        re.DOTALL,
    )

    for match in connect_pattern.finditer(content):
        path = match.group(1)
        config_str = match.group(2)

        controller = ""
        action = "index"
        prefix = ""
        plugin = ""

        # Extract controller
        ctrl_match = re.search(
            r"['\"]controller['\"]\s*=>\s*['\"](\w+)['\"]",
            config_str,
        )
        if ctrl_match:
            controller = ctrl_match.group(1)

        # Extract action
        act_match = re.search(
            r"['\"]action['\"]\s*=>\s*['\"](\w+)['\"]",
            config_str,
        )
        if act_match:
            action = act_match.group(1)

        # Extract prefix (admin panel routing)
        prefix_match = re.search(
            r"['\"]prefix['\"]\s*=>\s*['\"](\w+)['\"]",
            config_str,
        )
        if prefix_match:
            prefix = prefix_match.group(1)

        # Extract plugin
        plugin_match = re.search(
            r"['\"]plugin['\"]\s*=>\s*['\"](\w+)['\"]",
            config_str,
        )
        if plugin_match:
            plugin = plugin_match.group(1)

        if not controller:
            # Try to extract from path pattern: /:controller/:action/:id
            path_ctrl_match = re.search(r":controller", path)
            if path_ctrl_match:
                controller = ":controller"

        if controller:
            route = RouteNode(
                path=path,
                http_method="GET",
                controller=controller + "Controller"
                if controller != ":controller"
                else controller,
                action=action,
                plugin=plugin,
                prefix=prefix,
                is_convention=False,
            )
            route.compute_id(path)

            edge = None
            if controller != ":controller":
                action_fqn = f"{controller}Controller::{action}"
                edge = HandlesRouteEdge(
                    from_id=make_node_id("Action", action_fqn),
                    to_id=route.node_id,
                )

            results.append((route, edge))

    return results


def discover_v2_routes(
    project_root: str,
) -> list[tuple[RouteNode, HandlesRouteEdge | None]]:
    """
    Discover and parse CakePHP 2 routes from app/Config/routes.php.

    Args:
        project_root: Absolute path to the CakePHP project root.

    Returns:
        List of (RouteNode, HandlesRouteEdge or None) tuples.
    """
    from pathlib import Path

    routes_file = Path(project_root) / "app" / "Config" / "routes.php"
    if not routes_file.exists():
        return []

    try:
        content = routes_file.read_text(errors="ignore")
    except Exception:
        return []

    return parse_v2_routes_file(content)

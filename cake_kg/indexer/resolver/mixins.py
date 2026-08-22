"""
Mixin Resolver — Behavior, Component, and Helper composition.

Resolves $this->addBehavior(), $this->loadComponent(), $this->addHelper()
calls from initialize() methods.
"""

from __future__ import annotations

import re
from typing import Any

from cake_kg.indexer.parser import (
    Node,
    extract_method_calls,
    extract_methods,
)
from cake_kg.indexer.resolver.inflector import Inflector
from cake_kg.models.nodes import make_node_id
from cake_kg.models.edges import UsesBehaviorEdge, UsesComponentEdge

_inflector = Inflector()

# CakePHP mixin loading methods
MIXIN_METHODS = {
    "addBehavior": "Behavior",
    "loadComponent": "Component",
    "addHelper": "Helper",
}


def resolve_mixins(
    class_name: str,
    class_node: Node,
    class_type: str = "OrmTable",
) -> list[dict[str, Any]]:
    """
    Extract mixin (Behavior/Component/Helper) loading from initialize().

    Returns list of dicts with keys:
        mixin_type, mixin_name, mixin_fqn, config, edge
    """
    results: list[dict[str, Any]] = []
    methods = extract_methods(class_node)

    for method in methods:
        if method["name"] != "initialize":
            continue

        calls = extract_method_calls(method["node"])
        for call in calls:
            if call["object"] != "$this":
                continue
            if call["method"] not in MIXIN_METHODS:
                continue

            mixin_type = MIXIN_METHODS[call["method"]]
            args = call.get("arguments", [])
            if not args:
                continue

            mixin_name = args[0].strip("'\"")

            # Handle plugin prefix
            plugin = ""
            if "." in mixin_name:
                plugin, mixin_name = mixin_name.rsplit(".", 1)

            # Build the expected class name
            if mixin_type == "Behavior" and not mixin_name.endswith("Behavior"):
                mixin_class = mixin_name + "Behavior"
            elif mixin_type == "Component" and not mixin_name.endswith("Component"):
                mixin_class = mixin_name + "Component"
            elif mixin_type == "Helper" and not mixin_name.endswith("Helper"):
                mixin_class = mixin_name + "Helper"
            else:
                mixin_class = mixin_name

            # Parse config from second argument
            config: dict[str, str] = {}
            if len(args) > 1:
                config_str = args[1]
                pairs = re.findall(
                    r"['\"](\w+)['\"]\s*=>\s*([^,\]]+)",
                    config_str,
                )
                config = {k: v.strip("'\" ") for k, v in pairs}

            from_id = make_node_id(class_type, class_name)
            to_id = make_node_id(mixin_type, mixin_class)

            if mixin_type == "Behavior":
                edge = UsesBehaviorEdge(
                    from_id=from_id,
                    to_id=to_id,
                    config=config,
                )
            elif mixin_type == "Component":
                edge = UsesComponentEdge(
                    from_id=from_id,
                    to_id=to_id,
                    config=config,
                )
            else:
                edge = None  # Helper edges handled separately

            results.append({
                "mixin_type": mixin_type,
                "mixin_name": mixin_name,
                "mixin_class": mixin_class,
                "plugin": plugin,
                "config": config,
                "from_id": from_id,
                "to_id": to_id,
                "edge": edge,
            })

    return results


def resolve_inherited_initialize(
    class_node: Node,
    parent_class_name: str,
) -> bool:
    """
    Check if a class defines its own initialize() or inherits it.

    Returns True if initialize() is defined in this class.
    """
    methods = extract_methods(class_node)
    return any(m["name"] == "initialize" for m in methods)

"""
ORM Association Resolver.

Resolves CakePHP ORM associations: belongsTo, hasMany, hasOne,
belongsToMany. Handles both explicit $this->belongsTo() calls
in initialize() and magic $this->Articles property access on Tables.
"""

from __future__ import annotations

import re
from typing import Any

from cake_kg.indexer.parser import (
    find_nodes_by_type,
    get_node_text,
    extract_method_calls,
    Node,
)
from cake_kg.indexer.resolver.inflector import Inflector
from cake_kg.models.nodes import make_node_id
from cake_kg.models.edges import HasAssociationEdge, FetchesTableEdge


_inflector = Inflector()

# CakePHP association methods
ASSOCIATION_METHODS = {
    "belongsTo", "hasOne", "hasMany", "belongsToMany",
}


def resolve_associations(
    class_name: str,
    class_node: Node,
    plugin: str = "",
) -> list[HasAssociationEdge]:
    """
    Extract ORM associations from a Table class's initialize() method.

    Looks for patterns like:
        $this->belongsTo('Authors', [...])
        $this->hasMany('Comments')
        $this->belongsToMany('Tags', ['joinTable' => 'articles_tags'])
    """
    edges: list[HasAssociationEdge] = []

    # Find initialize method
    from cake_kg.indexer.parser import extract_methods
    methods = extract_methods(class_node)

    for method in methods:
        if method["name"] != "initialize":
            continue

        calls = extract_method_calls(method["node"])
        for call in calls:
            if call["object"] != "$this":
                continue
            if call["method"] not in ASSOCIATION_METHODS:
                continue

            assoc_type = call["method"]
            args = call.get("arguments", [])

            if not args:
                continue

            # First argument is the associated model name (string)
            target_name = args[0].strip("'\"")

            # Handle plugin prefix (e.g. 'DebugKit.Panels')
            target_plugin = ""
            if "." in target_name:
                target_plugin, target_name = target_name.rsplit(".", 1)

            # Compute foreign key by convention
            foreign_key = ""
            join_table = ""

            if assoc_type == "belongsTo":
                foreign_key = _inflector.underscore(
                    _inflector.singularize(target_name)
                ) + "_id"
            elif assoc_type in ("hasMany", "hasOne"):
                foreign_key = _inflector.underscore(
                    _inflector.singularize(
                        class_name.replace("Table", "")
                    )
                ) + "_id"
            elif assoc_type == "belongsToMany":
                # Convention: join table is alphabetical combo
                names = sorted([
                    _inflector.underscore(class_name.replace("Table", "")),
                    _inflector.underscore(target_name),
                ])
                join_table = "_".join(names)

            # Parse config array from second argument if present
            config: dict[str, Any] = {}
            if len(args) > 1:
                config_str = args[1]
                # Try to extract foreignKey from config
                fk_match = re.search(
                    r"['\"]foreignKey['\"]\s*=>\s*['\"](\w+)['\"]",
                    config_str,
                )
                if fk_match:
                    foreign_key = fk_match.group(1)

                jt_match = re.search(
                    r"['\"]joinTable['\"]\s*=>\s*['\"](\w+)['\"]",
                    config_str,
                )
                if jt_match:
                    join_table = jt_match.group(1)

            from_id = make_node_id("OrmTable", class_name)
            to_id = make_node_id("OrmTable", target_name + "Table")

            edges.append(HasAssociationEdge(
                from_id=from_id,
                to_id=to_id,
                association_type=assoc_type,
                foreign_key=foreign_key,
                join_table=join_table,
                conditions=config,
            ))

    return edges


def resolve_table_fetches(
    method_node: Node,
    class_name: str,
    class_fqn: str,
) -> list[FetchesTableEdge]:
    """
    Resolve $this->Articles style magic property access and
    fetchTable() / TableRegistry calls.

    Returns FetchesTableEdge with appropriate confidence score.
    """
    edges: list[FetchesTableEdge] = []
    calls = extract_method_calls(method_node)

    for call in calls:
        # $this->fetchTable('Articles')
        if call["object"] == "$this" and call["method"] == "fetchTable":
            args = call.get("arguments", [])
            if args:
                table_name = args[0].strip("'\"")
                if table_name.startswith("$"):
                    # Dynamic variable — low confidence
                    confidence = 0.1
                    table_name = "Unknown"
                else:
                    confidence = 1.0

                edges.append(FetchesTableEdge(
                    from_id=make_node_id("Method", f"{class_fqn}::{call['method']}"),
                    to_id=make_node_id("OrmTable", table_name + "Table"),
                    confidence=confidence,
                ))

    # Also check for magic property access: $this->Articles->find(...)
    from cake_kg.indexer.parser import extract_property_accesses
    accesses = extract_property_accesses(method_node)

    for access in accesses:
        prop = access["property"]
        # Convention: if property starts with uppercase, it's a model
        if prop and prop[0].isupper():
            edges.append(FetchesTableEdge(
                from_id=make_node_id("Method", f"{class_fqn}::method"),
                to_id=make_node_id("OrmTable", prop + "Table"),
                confidence=0.8,
            ))

    return edges

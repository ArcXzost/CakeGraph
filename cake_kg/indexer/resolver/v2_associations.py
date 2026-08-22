"""
CakePHP 2 Association Resolver.

Resolves CakePHP 2 array-based model associations:

    public $belongsTo = ['Margin' => ['className' => 'Margin', ...]];
    public $hasMany = ['Margindetail'];
    public $hasOne = ['Profile'];
    public $hasAndBelongsToMany = ['Tag'];

Where associations are declared as class properties, not method calls.
Uses tree-sitter AST traversal to extract property declarations.
"""

from __future__ import annotations

from typing import Any

from cake_kg.indexer.parser import (
    Node,
    find_first_node_by_type,
    find_nodes_by_type,
    get_node_text,
)
from cake_kg.indexer.resolver.inflector import Inflector
from cake_kg.models.edges import HasAssociationEdge
from cake_kg.models.nodes import make_node_id

_inflector = Inflector()

# CakePHP 2 association types
V2_ASSOCIATION_TYPES = {
    "belongsTo": "belongsTo",
    "hasMany": "hasMany",
    "hasOne": "hasOne",
    "hasAndBelongsToMany": "belongsToMany",
}


def resolve_v2_associations(
    class_name: str,
    class_node: Node,
    plugin: str = "",
) -> list[HasAssociationEdge]:
    """
    Extract CakePHP 2-style array associations from a Model class.

    Parses class property declarations looking for:
        public $belongsTo = array(...);
        public $hasMany = [...];
        public $hasOne = 'ModelName';

    Uses tree-sitter AST to find property declarations with
    specific names rather than parsing PHP source with regex.
    """
    edges: list[HasAssociationEdge] = []

    # Find all property declarations in the class
    for prop_node in find_nodes_by_type(class_node, "property_declaration"):
        # Get the property name
        prop_name = _get_property_name(prop_node)
        if not prop_name or prop_name not in V2_ASSOCIATION_TYPES:
            continue

        assoc_type = V2_ASSOCIATION_TYPES[prop_name]

        # Get the property value (the assignment expression)
        targets = _extract_property_value(prop_node)

        for target_name in targets:
            # Handle plugin prefix (e.g. 'Plugin.ModelName')
            target_plugin = ""
            clean_name = target_name
            if "." in target_name:
                target_plugin, clean_name = target_name.rsplit(".", 1)

            # Compute convention-based foreign key
            foreign_key = ""
            join_table = ""

            if assoc_type == "belongsTo":
                foreign_key = (
                    _inflector.underscore(_inflector.singularize(clean_name)) + "_id"
                )
            elif assoc_type in ("hasMany", "hasOne"):
                foreign_key = (
                    _inflector.underscore(_inflector.singularize(class_name)) + "_id"
                )
            elif assoc_type == "belongsToMany":
                # Convention: join table is alphabetical combo
                names = sorted(
                    [
                        _inflector.underscore(class_name),
                        _inflector.underscore(clean_name),
                    ]
                )
                join_table = "_".join(names)

            from_id = make_node_id("Model", class_name)
            to_id = make_node_id("Model", clean_name)

            edges.append(
                HasAssociationEdge(
                    from_id=from_id,
                    to_id=to_id,
                    association_type=assoc_type,
                    foreign_key=foreign_key,
                    join_table=join_table,
                )
            )

    return edges


def _get_property_name(prop_node: Node) -> str | None:
    """Extract the property name (e.g. '$belongsTo' -> 'belongsTo')."""
    for child in prop_node.children:
        if child.type == "property_element":
            # Get the variable name within the property element
            var_node = find_first_node_by_type(child, "variable_name")
            if var_node:
                text = get_node_text(var_node)
                return text.lstrip("$")
            # Also check for plain name nodes
            name_node = find_first_node_by_type(child, "name")
            if name_node:
                text = get_node_text(name_node)
                return text.lstrip("$")
    return None


def _extract_property_value(prop_node: Node) -> list[str]:
    """
    Extract association target names from a property value.

    Handles multiple formats:
        public $hasMany = array('Model1', 'Model2');
        public $belongsTo = array('Model' => array(...));
        public $hasOne = 'Model';
    """
    targets: list[str] = []

    # Find the value (right side of =)
    # The property_declaration contains property_element which has the value
    for child in prop_node.children:
        if child.type == "property_element":
            value_node = _find_value_node(child)
            if value_node:
                targets = _parse_value_to_names(value_node)

    return targets


def _find_value_node(node: Node) -> Node | None:
    """Find the assignment value (RHS of =) in a property element."""
    # Walk children looking for the value expression
    # In tree-sitter-php, the property_element has: variable_name, =, value
    for child in node.children:
        if child.type in (
            "expression_statement",
            "array_creation_expression",
            "string",
            "binary_expression",
        ):
            return child
        # Direct value nodes
        if child.is_named and child.type not in ("variable_name",):
            return child
    return None


def _parse_value_to_names(value_node: Node) -> list[str]:
    """
    Parse an array or string value to extract model names.

    Covers:
      - array('Model') -> ['Model']
      - array('Alias' => array(...)) -> ['Alias']
      - 'Model' (string) -> ['Model']
      - [...] (short array syntax) -> [...]
    """
    node_type = value_node.type
    text = get_node_text(value_node)

    if node_type == "array_creation_sequence" or "array" in node_type:
        return _parse_array_items(value_node)

    elif node_type in ("string", "encapsed_string"):
        # Single string: 'Model' or "Model"
        return [text.strip("'\"")]

    else:
        # Fallback: try regex on raw text
        import re

        matches = re.findall(r"['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", text)
        if matches:
            return matches
        return []


def _parse_array_items(array_node: Node) -> list[str]:
    """Parse items from an array creation expression."""
    targets: list[str] = []

    for item_node in find_nodes_by_type(array_node, "array_element_initializer"):
        # Check for keyed item: 'Alias' => array(...)
        children = item_node.children
        if len(children) >= 2:
            first = children[0]
            if first.type in ("string", "encapsed_string"):
                key = get_node_text(first).strip("'\"")
                # This is an alias key (e.g., 'Margin' => array(...))
                targets.append(key)
            else:
                # Unkeyed string value
                text = get_node_text(first).strip("'\"")
                if text and first.type in ("string", "encapsed_string"):
                    targets.append(text)

    # Also check for bare strings in the array (e.g., array('Model1', 'Model2'))
    if not targets:
        # Check for direct string expressions
        for child in array_node.children:
            if child.type in ("string", "encapsed_string"):
                targets.append(get_node_text(child).strip("'\""))

    return targets

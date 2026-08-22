"""
CakePHP 2 Components Resolver.

Resolves CakePHP 2's $components array syntax:

    class MyController extends AppController {
        public $components = ['Session', 'RequestHandler', 'Auth' => ['authorize' => 'Controller']];
    }

This is distinct from CakePHP 3+'s $this->loadComponent() approach.
"""

from __future__ import annotations

from cake_kg.indexer.parser import (
    Node,
    find_first_node_by_type,
    find_nodes_by_type,
    get_node_text,
)
from cake_kg.models.edges import UsesComponentEdge
from cake_kg.models.nodes import make_node_id


def resolve_v2_components(
    class_name: str,
    class_node: Node,
    class_fqn: str = "",
) -> list[UsesComponentEdge]:
    """
    Extract CakePHP 2 $components array from a Controller class.

    Returns UsesComponentEdge instances linking controller to component.
    """
    edges: list[UsesComponentEdge] = []

    # Find public $components property
    for prop_node in find_nodes_by_type(class_node, "property_declaration"):
        prop_name = _get_property_name(prop_node)
        if prop_name != "components":
            continue

        component_names = _extract_array_values(prop_node)
        for comp_name in component_names:
            # Normalize: 'Session' -> 'SessionComponent'
            if not comp_name.endswith("Component"):
                comp_full = comp_name + "Component"
            else:
                comp_full = comp_name

            edges.append(
                UsesComponentEdge(
                    from_id=make_node_id("Controller", class_name),
                    to_id=make_node_id("Component", comp_full),
                    config={},
                )
            )

    return edges


def resolve_v2_helpers(
    class_name: str,
    class_node: Node,
    class_fqn: str = "",
) -> list[dict]:
    """
    Extract CakePHP 2 $helpers array from a Controller.
    Returns a list of helper names.
    """
    helpers: list[str] = []

    for prop_node in find_nodes_by_type(class_node, "property_declaration"):
        prop_name = _get_property_name(prop_node)
        if prop_name != "helpers":
            continue

        helper_names = _extract_array_values(prop_node)
        for h_name in helper_names:
            if not h_name.endswith("Helper"):
                h_name = h_name + "Helper"
            helpers.append(h_name)

    return helpers


def _get_property_name(prop_node: Node) -> str | None:
    """Extract the property name from a property declaration."""
    for child in prop_node.children:
        if child.type == "property_element":
            var_node = find_first_node_by_type(child, "variable_name")
            if var_node:
                text = get_node_text(var_node)
                return text.lstrip("$")
            name_node = find_first_node_by_type(child, "name")
            if name_node:
                text = get_node_text(name_node)
                return text.lstrip("$")
    return None


def _extract_array_values(prop_node: Node) -> list[str]:
    """Extract string values from an array property assignment."""
    values: list[str] = []

    for child in prop_node.children:
        if child.type == "property_element":
            value_node = _find_rhs_value(child)
            if value_node:
                values = _collect_strings(value_node)

    return values


def _find_rhs_value(node: Node) -> Node | None:
    """Find the RHS value in a property element (= value)."""
    for child in node.children:
        if child.is_named and child.type not in ("variable_name",):
            return child
    return None


def _collect_strings(value_node: Node) -> list[str]:
    """Recursively collect string literals from an array expression."""
    strings: list[str] = []

    if value_node.type in ("string", "encapsed_string"):
        strings.append(get_node_text(value_node).strip("'\""))

    elif "array" in value_node.type or value_node.type == "array_element_initializer":
        for child in value_node.children:
            strings.extend(_collect_strings(child))

    # Also check keyed array elements: 'Auth' => [...]
    for child in value_node.children:
        if child.type == "array_element_initializer":
            for subchild in child.children:
                if subchild.type in ("string", "encapsed_string"):
                    strings.append(get_node_text(subchild).strip("'\""))

    return strings

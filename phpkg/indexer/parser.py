"""
Tree-sitter PHP parser.

Parses PHP source files into syntax trees using tree-sitter-php.
Provides utilities to extract class definitions, methods, properties,
use statements, and other structural elements from the AST.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import tree_sitter_php as tsphp
from tree_sitter import Language, Parser, Node, Tree


# Initialize the PHP language and parser
PHP_LANGUAGE = Language(tsphp.language_php())
_parser = Parser(PHP_LANGUAGE)


def get_parser() -> Parser:
    """Return the singleton PHP parser."""
    return _parser


def parse_php_file(source: bytes | str) -> Tree:
    """
    Parse PHP source code and return the syntax tree.

    Args:
        source: PHP source code as bytes or string.

    Returns:
        tree-sitter Tree object.
    """
    if isinstance(source, str):
        source = source.encode("utf-8")
    return _parser.parse(source)


def parse_php_file_path(file_path: str | Path) -> Tree:
    """Parse a PHP file from disk."""
    content = Path(file_path).read_bytes()
    return parse_php_file(content)


# ---------------------------------------------------------------------------
# AST traversal utilities
# ---------------------------------------------------------------------------
def walk_tree(node: Node):
    """
    Depth-first traversal of the AST, yielding each node.
    """
    yield node
    for child in node.children:
        yield from walk_tree(child)


def find_nodes_by_type(root: Node, node_type: str) -> list[Node]:
    """Find all descendant nodes of a specific type."""
    return [n for n in walk_tree(root) if n.type == node_type]


def find_first_node_by_type(root: Node, node_type: str) -> Node | None:
    """Find the first descendant node of a specific type."""
    for n in walk_tree(root):
        if n.type == node_type:
            return n
    return None


def get_node_text(node: Node) -> str:
    """Get the text content of a node."""
    return node.text.decode("utf-8") if node.text else ""


# ---------------------------------------------------------------------------
# PHP-specific extraction helpers
# ---------------------------------------------------------------------------
def extract_classes(root: Node) -> list[dict[str, Any]]:
    """
    Extract all class declarations from the AST.

    Returns list of dicts with keys:
        name, parent_class, interfaces, node, start_line, end_line
    """
    classes = []
    for node in find_nodes_by_type(root, "class_declaration"):
        info: dict[str, Any] = {
            "name": "",
            "parent_class": "",
            "interfaces": [],
            "node": node,
            "start_line": node.start_point[0] + 1,
            "end_line": node.end_point[0] + 1,
        }

        # Class name
        name_node = find_first_node_by_type(node, "name")
        if name_node:
            info["name"] = get_node_text(name_node)

        # Parent class (extends)
        base_clause = find_first_node_by_type(node, "base_clause")
        if base_clause:
            name_node = find_first_node_by_type(base_clause, "name")
            qname_node = find_first_node_by_type(
                base_clause, "qualified_name"
            )
            if qname_node:
                info["parent_class"] = get_node_text(qname_node)
            elif name_node:
                info["parent_class"] = get_node_text(name_node)

        # Interfaces (implements)
        impl_clause = find_first_node_by_type(
            node, "class_interface_clause"
        )
        if impl_clause:
            for n in find_nodes_by_type(impl_clause, "name"):
                info["interfaces"].append(get_node_text(n))

        classes.append(info)
    return classes


def extract_methods(class_node: Node) -> list[dict[str, Any]]:
    """
    Extract all method declarations from a class node.

    Returns list of dicts with keys:
        name, visibility, is_static, return_type, parameters,
        docblock, start_line, end_line, node
    """
    methods = []
    for node in find_nodes_by_type(class_node, "method_declaration"):
        info: dict[str, Any] = {
            "name": "",
            "visibility": "public",
            "is_static": False,
            "return_type": "",
            "parameters": [],
            "docblock": "",
            "start_line": node.start_point[0] + 1,
            "end_line": node.end_point[0] + 1,
            "node": node,
        }

        # Method name
        name_node = find_first_node_by_type(node, "name")
        if name_node:
            info["name"] = get_node_text(name_node)

        # Visibility modifier
        for child in node.children:
            if child.type == "visibility_modifier":
                info["visibility"] = get_node_text(child)
            elif child.type == "static_modifier":
                info["is_static"] = True

        # Parameters
        param_list = find_first_node_by_type(
            node, "formal_parameters"
        )
        if param_list:
            for param in find_nodes_by_type(
                param_list, "simple_parameter"
            ):
                pname = find_first_node_by_type(param, "variable_name")
                if pname:
                    info["parameters"].append(get_node_text(pname))

        # Return type
        ret_type = find_first_node_by_type(node, "return_type")
        if ret_type:
            info["return_type"] = get_node_text(ret_type).lstrip(": ")

        # Docblock (check preceding sibling)
        prev = node.prev_sibling
        if prev and prev.type == "comment":
            text = get_node_text(prev)
            if text.startswith("/**"):
                info["docblock"] = text

        methods.append(info)
    return methods


def extract_use_statements(root: Node) -> list[dict[str, str]]:
    """
    Extract PHP use statements.

    Returns list of dicts with keys: fqn, alias
    """
    uses = []
    for node in find_nodes_by_type(root, "namespace_use_declaration"):
        for clause in find_nodes_by_type(
            node, "namespace_use_clause"
        ):
            fqn = ""
            alias = ""
            qname = find_first_node_by_type(clause, "qualified_name")
            if qname:
                fqn = get_node_text(qname)
            alias_node = find_first_node_by_type(
                clause, "namespace_aliasing_clause"
            )
            if alias_node:
                name_node = find_first_node_by_type(alias_node, "name")
                if name_node:
                    alias = get_node_text(name_node)
            uses.append({"fqn": fqn, "alias": alias})
    return uses


def extract_namespace(root: Node) -> str:
    """Extract the namespace declaration."""
    ns_node = find_first_node_by_type(root, "namespace_definition")
    if ns_node:
        name_node = find_first_node_by_type(ns_node, "namespace_name")
        if name_node:
            return get_node_text(name_node)
    return ""


def extract_property_accesses(method_node: Node) -> list[dict[str, str]]:
    """
    Extract $this->property accesses within a method.

    Returns list of dicts with keys: object, property
    """
    accesses = []
    for node in find_nodes_by_type(
        method_node, "member_access_expression"
    ):
        children = node.children
        if len(children) >= 3:
            obj = get_node_text(children[0])
            prop = get_node_text(children[-1])
            if obj == "$this":
                accesses.append({"object": obj, "property": prop})
    return accesses


def extract_method_calls(method_node: Node) -> list[dict[str, Any]]:
    """
    Extract method calls within a method body.

    Returns list of dicts with keys: object, method, arguments
    """
    calls = []
    for node in find_nodes_by_type(
        method_node, "member_call_expression"
    ):
        info: dict[str, Any] = {"object": "", "method": "", "arguments": []}
        children = node.children
        if len(children) >= 3:
            info["object"] = get_node_text(children[0])
            # Find the method name (usually after ->)
            # Must look at direct children to avoid matching 'name' inside variable_name (e.g. $this)
            for child in children:
                if child.type == "name":
                    info["method"] = get_node_text(child)
                    break
            
            # Extract arguments
            args = find_first_node_by_type(node, "arguments")
            if args:
                for arg in find_nodes_by_type(args, "argument"):
                    info["arguments"].append(get_node_text(arg))
        calls.append(info)
    return calls


def extract_static_calls(method_node: Node) -> list[dict[str, Any]]:
    """
    Extract static method calls (e.g. TableRegistry::getTableLocator()).

    Returns list of dicts with keys: class_name, method, arguments
    """
    calls = []
    for node in find_nodes_by_type(
        method_node, "scoped_call_expression"
    ):
        info: dict[str, Any] = {
            "class_name": "",
            "method": "",
            "arguments": [],
        }
        scope = find_first_node_by_type(node, "name")
        if scope:
            info["class_name"] = get_node_text(scope)
        # Get the method name after ::
        name_nodes = find_nodes_by_type(node, "name")
        if len(name_nodes) >= 2:
            info["method"] = get_node_text(name_nodes[1])
        calls.append(info)
    return calls

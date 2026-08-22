"""
View Template Binder.

Resolves the binding between controllers/actions and their view templates.
Handles CakePHP 3.x (.ctp) and 4.x/5.x (.php) template extensions.
Also resolves $this->set() and compact() to identify template variables.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from cake_kg.indexer.parser import (
    Node,
    extract_method_calls,
    find_nodes_by_type,
    get_node_text,
)
from cake_kg.indexer.resolver.inflector import Inflector
from cake_kg.models.nodes import make_node_id

_inflector = Inflector()


def resolve_template_path(
    controller_name: str,
    action_name: str,
    project_root: str,
    plugin: str = "",
    prefix: str = "",
    cake_version: int = 4,
) -> str | None:
    """
    Resolve the template file path for a controller action.

    CakePHP conventions:
        4.x/5.x: templates/{Controller}/{action}.php
        3.x:     src/Template/{Controller}/{action}.ctp

    Returns the resolved path or None if no file found.
    """
    folder = _inflector.template_folder(controller_name)

    if cake_version >= 4:
        # CakePHP 4.x/5.x
        candidates = [
            Path(project_root) / "templates" / folder / f"{action_name}.php",
        ]
        if prefix:
            candidates.insert(
                0,
                Path(project_root)
                / "templates"
                / prefix
                / folder
                / f"{action_name}.php",
            )
        if plugin:
            candidates.insert(
                0,
                Path(project_root)
                / "plugins"
                / plugin
                / "templates"
                / folder
                / f"{action_name}.php",
            )
    elif cake_version == 2:
        # CakePHP 2.x: app/View/Controller/action.ctp
        candidates = [
            Path(project_root) / "app" / "View" / folder / f"{action_name}.ctp",
        ]
        if prefix:
            candidates.insert(
                0,
                Path(project_root)
                / "app"
                / "View"
                / prefix
                / folder
                / f"{action_name}.ctp",
            )
    else:
        # CakePHP 3.x
        candidates = [
            Path(project_root) / "src" / "Template" / folder / f"{action_name}.ctp",
        ]
        if prefix:
            candidates.insert(
                0,
                Path(project_root)
                / "src"
                / "Template"
                / prefix
                / folder
                / f"{action_name}.ctp",
            )

    for path in candidates:
        if path.exists():
            return str(path)

    # Return the expected path even if file doesn't exist
    return str(candidates[0]) if candidates else None


def extract_template_vars(method_node: Node) -> list[str]:
    """
    Extract template variables from $this->set() and compact() calls.

    Handles patterns:
        $this->set('articles', $articles)
        $this->set(compact('articles', 'categories'))
        $this->set(['articles' => $articles])
    """
    vars_found: list[str] = []
    calls = extract_method_calls(method_node)

    for call in calls:
        if call["object"] != "$this" or call["method"] != "set":
            continue

        args = call.get("arguments", [])
        if not args:
            continue

        arg0 = args[0].strip()

        # Pattern: compact('var1', 'var2', ...)
        compact_match = re.findall(
            r"compact\s*\((.*?)\)",
            " ".join(args),
            re.DOTALL,
        )
        if compact_match:
            for match in compact_match:
                names = re.findall(r"['\"](\w+)['\"]", match)
                vars_found.extend(names)
            continue

        # Pattern: $this->set('key', $value)
        if len(args) >= 2:
            key = args[0].strip("'\"")
            if key and not key.startswith("$") and not key.startswith("["):
                vars_found.append(key)
            continue

        # Pattern: $this->set(['key' => $value])
        if arg0.startswith("["):
            keys = re.findall(r"['\"](\w+)['\"]\s*=>", arg0)
            vars_found.extend(keys)

    return list(set(vars_found))


def extract_elements_used(template_content: str) -> list[str]:
    """
    Extract element references from template content.

    Looks for:
        $this->element('sidebar/navigation')
        echo $this->element('Users/profile_card')
    """
    elements = re.findall(
        r"\$this->element\s*\(\s*['\"]([^'\"]+)['\"]",
        template_content,
    )
    return list(set(elements))


def extract_helpers_used(template_content: str) -> list[str]:
    """
    Extract helper usage from template content.

    Looks for:
        $this->Html->link(...)
        $this->Form->create(...)
        $this->Paginator->numbers()
    """
    helpers = re.findall(
        r"\$this->(\w+)->",
        template_content,
    )
    # Filter common CakePHP helpers
    known_helpers = {
        "Html",
        "Form",
        "Flash",
        "Paginator",
        "Url",
        "Text",
        "Time",
        "Number",
        "Breadcrumbs",
    }
    return list(set(h for h in helpers if h in known_helpers or h[0].isupper()))


def extract_layout(template_content: str) -> str:
    """
    Extract layout reference.

    Looks for: $this->layout = 'admin'
    """
    match = re.search(
        r"\$this->layout\s*=\s*['\"](\w+)['\"]",
        template_content,
    )
    return match.group(1) if match else "default"

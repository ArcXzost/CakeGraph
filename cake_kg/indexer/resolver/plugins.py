"""
Plugin Namespace Resolver.

Resolves CakePHP plugin namespace patterns like 'Plugin.ModelName'
and maps plugin directory structures to the knowledge graph.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from cake_kg.indexer.resolver.inflector import Inflector
from cake_kg.models.nodes import PluginNode, make_node_id

_inflector = Inflector()


def resolve_plugin_reference(reference: str) -> tuple[str, str]:
    """
    Parse a CakePHP plugin-prefixed reference.

    e.g. "DebugKit.Panels" → ("DebugKit", "Panels")
         "Articles"        → ("", "Articles")
    """
    if "." in reference:
        plugin, name = reference.split(".", 1)
        return plugin, name
    return "", reference


def discover_plugins(project_root: str) -> list[PluginNode]:
    """
    Discover CakePHP plugins by scanning the plugins/ directory
    and composer.json.

    Returns list of PluginNode instances.
    """
    plugins: list[PluginNode] = []
    root = Path(project_root)

    # Check plugins/ directory
    plugins_dir = root / "plugins"
    if plugins_dir.is_dir():
        for plugin_dir in plugins_dir.iterdir():
            if plugin_dir.is_dir() and not plugin_dir.name.startswith("."):
                plugin = PluginNode(
                    name=plugin_dir.name,
                    namespace=plugin_dir.name,
                    path=str(plugin_dir),
                    is_loaded=True,
                )
                plugin.compute_id(plugin_dir.name)
                plugins.append(plugin)

    # Check composer.json for plugin dependencies
    composer = root / "composer.json"
    if composer.exists():
        try:
            data = json.loads(composer.read_text())
            requires = {**data.get("require", {}), **data.get("require-dev", {})}
            for pkg in requires:
                if "/" in pkg:
                    # CakePHP plugins usually have a cakephp- prefix
                    # or are under cakephp/ namespace
                    vendor, name = pkg.split("/", 1)
                    if "cake" in vendor.lower() or "cake" in name.lower():
                        plugin_name = _inflector.camelize(
                            name.replace("cakephp-", "").replace("-", "_")
                        )
                        plugin = PluginNode(
                            name=plugin_name,
                            namespace=f"{vendor}\\{plugin_name}",
                            path=str(root / "vendor" / pkg),
                            is_loaded=True,
                        )
                        plugin.compute_id(plugin_name)
                        plugins.append(plugin)
        except (json.JSONDecodeError, KeyError):
            pass

    return plugins


def resolve_plugin_file(
    file_path: str,
    project_root: str,
    plugins: list[PluginNode],
) -> str | None:
    """
    Determine which plugin a file belongs to.

    Returns the plugin name or None if it's in the main app.
    """
    rel = str(Path(file_path).relative_to(project_root))

    # Check if file is in plugins/ directory
    if rel.startswith("plugins/"):
        parts = rel.split("/")
        if len(parts) >= 2:
            return parts[1]

    # Check if file is in a vendor plugin path
    for plugin in plugins:
        if plugin.path and rel.startswith(
            str(Path(plugin.path).relative_to(project_root))
        ):
            return plugin.name

    return None


def detect_cake_version(project_root: str) -> int:
    """
    Detect the CakePHP major version from composer.json or project structure.

    Returns 2, 3, 4, or 5. Defaults to 4 if detection fails.

    Detection strategy:
      1. Check composer.json for cakephp/cakephp version constraint
      2. Check for CakePHP 2 signature: lib/Cake/ directory, AppModel in app/
    """
    root = Path(project_root)

    # Strategy 1: composer.json
    composer = root / "composer.json"
    if composer.exists():
        try:
            data = json.loads(composer.read_text())
            requires = data.get("require", {})
            cake_version = requires.get("cakephp/cakephp", "")

            if not cake_version:
                cake_version = requires.get("cakephp/app", "")

            if cake_version:
                if "^5" in cake_version or "~5" in cake_version:
                    return 5
                elif "^4" in cake_version or "~4" in cake_version:
                    return 4
                elif "^3" in cake_version or "~3" in cake_version:
                    return 3
                # Check for CakePHP 2 constraints (>=2, ~2, ^2)
                if re.search(r"[\^~]?2\.", cake_version):
                    return 2
        except (json.JSONDecodeError, KeyError):
            pass

    # Strategy 2: Check for CakePHP 2 structure (app/Model, lib/Cake)
    if (root / "lib" / "Cake").is_dir() and (root / "app" / "Model").is_dir():
        return 2

    # Strategy 3: Check for AppModel in app/ (CakePHP 2 pattern)
    if (root / "app" / "Model" / "AppModel.php").exists():
        return 2

    # Strategy 4: Check for ctp templates in app/View (CakePHP 2 pattern)
    if (root / "app" / "View" / "Layouts").is_dir():
        return 2

    return 4

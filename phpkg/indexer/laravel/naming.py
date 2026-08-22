"""
FQN, namespace and module resolution for Laravel files.

Unlike CakePHP 2 (no namespaces, class name == file name), Laravel classes are
PSR-4 namespaced, so the FQN has to be reconstructed from the declared
namespace -- falling back to the PSR-4 prefix map when the declaration is
absent.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

# Directory names that denote an architectural role rather than a domain module.
_ROLE_DIRS = {
    "Http", "Controllers", "Models", "Repositories", "Services", "Providers",
    "Middleware", "Requests", "Rules", "Traits", "Interfaces", "Observers",
    "Events", "Listeners", "Exceptions", "Console", "Commands", "Constants",
    "Helpers", "Utils", "Factories", "Scopes", "Logging", "View", "Facades",
    "Exports", "Custom",
}

# Class-name suffix -> node label. Order matters: the first match wins, so
# more specific suffixes must come first.
_SUFFIX_TO_LABEL: list[tuple[str, str]] = [
    ("ServiceProvider", "ServiceProvider"),
    ("Controller", "LaravelController"),
    ("Repository", "Repository"),
    ("Middleware", "LaravelMiddleware"),
    ("Observer", "Observer"),
    ("Request", "FormRequest"),
    ("Command", "ArtisanCommand"),
    ("Service", "Service"),
    ("Services", "Service"),
]


def extract_namespace(source: str) -> str:
    """Read the `namespace X\\Y;` declaration."""
    m = re.search(r"^\s*namespace\s+([A-Za-z0-9_\\]+)\s*;", source, re.MULTILINE)
    return m.group(1) if m else ""


def namespace_from_path(rel_path: str, psr4: dict[str, str]) -> str:
    """
    Derive a namespace from the file path via the PSR-4 map.

    Used when a file omits its namespace declaration.
    """
    p = PurePosixPath(rel_path)
    for prefix, directory in psr4.items():
        d = directory.rstrip("/")
        if rel_path.startswith(d + "/"):
            inner = p.parent.relative_to(d) if str(p.parent) != d else PurePosixPath("")
            parts = [x for x in inner.parts if x]
            return prefix.rstrip("\\") + ("\\" + "\\".join(parts) if parts else "")
    return ""


def build_fqn(namespace: str, class_name: str) -> str:
    return f"{namespace}\\{class_name}" if namespace else class_name


def infer_module(rel_path: str) -> str:
    """
    The domain module a file belongs to.

    app/CompanyManagement/Repositories/X.php  -> CompanyManagement
    app/Modules/SchemeManagement/Services/Y.php -> SchemaManagement's parent form:
                                                   Modules/SchemeManagement
    app/Http/Controllers/Z.php                -> "" (framework plumbing)
    """
    parts = PurePosixPath(rel_path).parts
    if not parts or parts[0] != "app":
        return ""
    rest = [p for p in parts[1:-1]]
    if not rest:
        return ""
    if rest[0] == "Modules" and len(rest) > 1:
        return f"Modules/{rest[1]}"
    if rest[0] in _ROLE_DIRS:
        return ""
    return rest[0]


def label_for_class(class_name: str, rel_path: str, parent_class: str = "") -> str:
    """
    Choose the graph node label for a Laravel class.

    Path wins over suffix for models, because this codebase's 729 models live in
    */Models/ but do not carry a `Model` suffix.
    """
    if "/Models/" in f"/{rel_path}":
        return "LaravelModel"
    if "/Observers/" in f"/{rel_path}":
        return "Observer"
    if "/Middleware/" in f"/{rel_path}":
        return "LaravelMiddleware"
    for suffix, label in _SUFFIX_TO_LABEL:
        if class_name.endswith(suffix):
            return label
    if parent_class in ("Model", "Authenticatable", "Pivot"):
        return "LaravelModel"
    if parent_class.endswith("Controller"):
        return "LaravelController"
    # Anything else is still worth indexing as a plain method owner.
    return ""


def short_class(fqn_or_name: str) -> str:
    """Last segment of a possibly-namespaced class reference."""
    return fqn_or_name.replace("::class", "").strip().rstrip("\\").split("\\")[-1]

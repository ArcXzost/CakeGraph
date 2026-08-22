"""
Configuration management for cake-kg.

Loads settings from phpkg.yaml in the project root, or ~/.config/phpkg/config.yaml.

The tool shipped as `cake-kg` before it grew Laravel support and a name that
admits it, so every lookup here falls back to the old spelling -- config file,
env vars and the on-disk graph directory. An existing install keeps working
untouched; nothing needs migrating.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class DatabaseConfig(BaseModel):
    # Default is ".phpkg/graph.db", but an existing ".cake-kg/" from before the
    # rename wins -- see get_db_path(). Sentinel rather than a literal so that
    # "did the user choose this path?" stays answerable.
    path: str = ""
    read_only: bool = False
    # Generations to retain besides the current one. Each is a full copy of the
    # database file (~460 MB on the codebase this was built against), which is
    # re-index while the MCP server holds its exclusive lock on the live one.
    # 1 is safe on POSIX (an unlinked file stays readable by its holder); 2 is
    # belt-and-braces.
    keep_generations: int = 2


class RepoConfig(BaseModel):
    """
    One indexable code root inside the project.

    A legacy PHP estate often holds two independent applications over one
    database -- the codebase this was built against has a CakePHP 2
    monolith at the top level and a Laravel app under app/laravel. They have
    different conventions, so each gets its own extractor and resolver set --
    but they share the graph, joined on physical DbTable nodes.
    """

    name: str
    # Path to this repo's root, relative to the project root (or absolute).
    root: str = "."
    # Which extractor/resolver family to use: "cake2", "cake3" or "laravel".
    stack: str = "cake2"
    # Relative path to the app directory within this repo.
    app_path: str = "app"
    # Paths (relative to this repo's root) to exclude from indexing.
    exclude: list[str] = Field(default_factory=list)
    # Laravel only: the namespace RouteServiceProvider applies to route files.
    route_namespace: str = ""
    # Laravel only: PSR-4 prefix -> directory, used to resolve FQNs.
    psr4: dict[str, str] = Field(default_factory=dict)


def detected_repos(project_root: str | Path) -> list[RepoConfig]:
    """
    Fall back to auto-detection when no config file declares repos.

    This used to be a hardcoded pair naming the private codebase phpkg was
    built against, which meant anyone else with no config file silently
    indexed a layout that did not exist in their project -- producing an empty
    graph and no clue why. Detection is derived from the project actually on
    disk, so the no-config case degrades to "works" rather than "works for one
    person".
    """
    from phpkg.detect import detect_repos

    return [
        RepoConfig(
            name=r.name,
            root=r.root,
            stack=r.stack,
            app_path=r.app_path,
            exclude=r.exclude,
            psr4=r.psr4,
        )
        for r in detect_repos(project_root)
    ]


class ProjectConfig(BaseModel):
    root: str = "."
    cakephp_core_path: str | None = None
    app_path: str = "app"
    plugins: list[str] = Field(default_factory=list)
    cake_version: int | None = None  # Auto-detect if None


class IndexerConfig(BaseModel):
    embeddings: bool = False
    nvidia_api_key: str | None = None
    community_detection: bool = True
    bm25_index: bool = True
    watch_debounce_ms: int = 500


class IdeHelpersConfig(BaseModel):
    enabled: bool = True
    output_dir: str = "."
    generate_phpstorm_meta: bool = True
    generate_ide_models: bool = True
    generate_ide_helpers: bool = True


class MCPConfig(BaseModel):
    transport: str = "stdio"
    port: int = 8765
    read_only: bool = True  # Default to read-only for MCP servers


class Config(BaseModel):
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    project: ProjectConfig = Field(default_factory=ProjectConfig)
    indexer: IndexerConfig = Field(default_factory=IndexerConfig)
    ide_helpers: IdeHelpersConfig = Field(default_factory=IdeHelpersConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    # Empty means "single repo, inferred from project config" (back-compat).
    repos: list[RepoConfig] = Field(default_factory=list)


_CONFIG: Config | None = None
_CONFIG_PATH: Path | None = None
_CONFIG_BY_ROOT: dict[str, Config] = {}


def find_config_path(project_root: str | Path = ".") -> Path | None:
    """Find the config file in project root or user config dir."""
    project_root = Path(project_root).resolve()

    # Project root first; `cake-kg.*` are the pre-rename spellings.
    for name in (
        "phpkg.yaml", "phpkg.yml", ".phpkg.yaml", ".phpkg.yml",
        "cake-kg.yaml", "cake-kg.yml", ".cake-kg.yaml", ".cake-kg.yml",
    ):
        path = project_root / name
        if path.exists():
            return path

    for user_config in (
        Path.home() / ".config" / "phpkg" / "config.yaml",
        Path.home() / ".config" / "cake-kg" / "config.yaml",
    ):
        if user_config.exists():
            return user_config

    return None


def load_config(project_root: str | Path = ".") -> Config:
    """
    Load configuration from file, with environment variable overrides.

    The result is cached *per project root*. Caching a single global config
    meant `phpkg index /path/to/proj` run from any other directory silently
    ignored that project's cake-kg.yaml -- including `cake_version: 2` -- because
    the CLI group had already primed the cache with cwd.
    """
    global _CONFIG, _CONFIG_PATH

    resolved_root = str(Path(project_root).resolve())
    cached = _CONFIG_BY_ROOT.get(resolved_root)
    if cached is not None:
        _CONFIG = cached
        return cached

    config_path = find_config_path(project_root)
    _CONFIG_PATH = config_path

    data: dict[str, Any] = {}

    if config_path:
        with open(config_path) as f:
            data = yaml.safe_load(f) or {}

    # Environment variable overrides
    # PHPKG_DB -> database.path (CAKE_KG_DB is the pre-rename name)
    if db_path := (os.environ.get("PHPKG_DB") or os.environ.get("CAKE_KG_DB")):
        data.setdefault("database", {})["path"] = db_path

    # PHPKG_READ_ONLY -> database.read_only / mcp.read_only
    if read_only := (
        os.environ.get("PHPKG_READ_ONLY") or os.environ.get("CAKE_KG_READ_ONLY")
    ):
        val = read_only.lower() in ("1", "true", "yes")
        data.setdefault("database", {})["read_only"] = val
        data.setdefault("mcp", {})["read_only"] = val

    # NVIDIA_API_KEY -> indexer.nvidia_api_key
    if nvidia_key := os.environ.get("NVIDIA_API_KEY"):
        data.setdefault("indexer", {})["nvidia_api_key"] = nvidia_key

    _CONFIG = Config(**data)
    _CONFIG_BY_ROOT[resolved_root] = _CONFIG
    return _CONFIG


def get_config() -> Config:
    """Get the loaded config (loads if needed)."""
    if _CONFIG is None:
        return load_config()
    return _CONFIG


def reset_config() -> None:
    """Reset config (for testing)."""
    global _CONFIG, _CONFIG_PATH
    _CONFIG = None
    _CONFIG_PATH = None
    _CONFIG_BY_ROOT.clear()


# ---------------------------------------------------------------------------
# Multi-repo resolution
# ---------------------------------------------------------------------------
class ResolvedRepo(BaseModel):
    """A RepoConfig with its root resolved to an absolute path."""

    name: str
    stack: str
    abs_root: str
    app_path: str
    exclude_abs: list[str]
    route_namespace: str = ""
    psr4: dict[str, str] = Field(default_factory=dict)

    def contains(self, abs_path: str) -> bool:
        """True if abs_path is inside this repo and not excluded."""
        if not abs_path.startswith(self.abs_root + os.sep) and abs_path != self.abs_root:
            return False
        return not any(
            abs_path == ex or abs_path.startswith(ex + os.sep)
            for ex in self.exclude_abs
        )

    def relative(self, abs_path: str) -> str:
        """Path relative to this repo's root -- what gets stored in the graph."""
        return os.path.relpath(abs_path, self.abs_root)


def resolve_repos(project_root: str | Path = ".") -> list[ResolvedRepo]:
    """
    Resolve the configured repos to absolute roots.

    Ordered by descending root length so that a nested repo (app/laravel) wins
    over its parent (.) when routing a file to its owner.
    """
    config = load_config(project_root)
    root = Path(project_root).resolve()
    declared = config.repos or detected_repos(root)

    resolved: list[ResolvedRepo] = []
    for repo in declared:
        abs_root = (
            repo.root
            if os.path.isabs(repo.root)
            else str((root / repo.root).resolve())
        )
        resolved.append(
            ResolvedRepo(
                name=repo.name,
                stack=repo.stack,
                abs_root=abs_root,
                app_path=repo.app_path,
                exclude_abs=[
                    str((Path(abs_root) / ex).resolve()) for ex in repo.exclude
                ],
                route_namespace=repo.route_namespace,
                psr4=repo.psr4,
            )
        )

    resolved.sort(key=lambda r: len(r.abs_root), reverse=True)
    return resolved


class RepoRouter:
    """Routes an absolute file path to the repo (and therefore stack) that owns it."""

    def __init__(self, repos: list[ResolvedRepo]):
        self.repos = repos

    @classmethod
    def for_project(cls, project_root: str | Path = ".") -> "RepoRouter":
        return cls(resolve_repos(project_root))

    def owner_of(self, abs_path: str) -> ResolvedRepo | None:
        """The most specific repo containing abs_path, or None if excluded/outside."""
        for repo in self.repos:  # already longest-root-first
            if repo.contains(abs_path):
                return repo
        return None

    def by_name(self, name: str) -> ResolvedRepo | None:
        return next((r for r in self.repos if r.name == name), None)


def get_db_path(project_root: str | Path = ".") -> str:
    """
    Resolved database path.

    With no explicit setting, an existing `.cake-kg/` directory is preferred
    over `.phpkg/`: the rename must not orphan a graph someone already built
    (they can be gigabytes and take many minutes to rebuild).
    """
    config = load_config(project_root)
    db_path = config.database.path
    root = Path(project_root).resolve()

    if not db_path:
        legacy = root / ".cake-kg"
        db_path = (
            ".cake-kg/graph.db"
            if legacy.is_dir() and not (root / ".phpkg").is_dir()
            else ".phpkg/graph.db"
        )

    if not os.path.isabs(db_path):
        db_path = str(root / db_path)

    return db_path


def get_project_root() -> Path:
    """Get the resolved project root from config."""
    config = get_config()
    return Path(config.project.root).resolve()

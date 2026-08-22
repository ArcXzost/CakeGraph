"""
Configuration management for cake-kg.

Loads settings from cake-kg.yaml in project root or ~/.config/cake-kg/config.yaml.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class DatabaseConfig(BaseModel):
    path: str = ".cake-kg/graph.db"
    read_only: bool = False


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


_CONFIG: Config | None = None
_CONFIG_PATH: Path | None = None


def find_config_path(project_root: str | Path = ".") -> Path | None:
    """Find the config file in project root or user config dir."""
    project_root = Path(project_root).resolve()

    # Check project root first
    for name in ("cake-kg.yaml", "cake-kg.yml", ".cake-kg.yaml", ".cake-kg.yml"):
        path = project_root / name
        if path.exists():
            return path

    # Check user config dir
    user_config = Path.home() / ".config" / "cake-kg" / "config.yaml"
    if user_config.exists():
        return user_config

    return None


def load_config(project_root: str | Path = ".") -> Config:
    """Load configuration from file, with environment variable overrides."""
    global _CONFIG, _CONFIG_PATH

    if _CONFIG is not None:
        return _CONFIG

    config_path = find_config_path(project_root)
    _CONFIG_PATH = config_path

    data: dict[str, Any] = {}

    if config_path:
        with open(config_path) as f:
            data = yaml.safe_load(f) or {}

    # Environment variable overrides
    # CAKE_KG_DB -> database.path
    if db_path := os.environ.get("CAKE_KG_DB"):
        data.setdefault("database", {})["path"] = db_path

    # CAKE_KG_READ_ONLY -> database.read_only / mcp.read_only
    if read_only := os.environ.get("CAKE_KG_READ_ONLY"):
        val = read_only.lower() in ("1", "true", "yes")
        data.setdefault("database", {})["read_only"] = val
        data.setdefault("mcp", {})["read_only"] = val

    # NVIDIA_API_KEY -> indexer.nvidia_api_key
    if nvidia_key := os.environ.get("NVIDIA_API_KEY"):
        data.setdefault("indexer", {})["nvidia_api_key"] = nvidia_key

    _CONFIG = Config(**data)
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


def get_db_path(project_root: str | Path = ".") -> str:
    """Get the resolved database path from config."""
    config = load_config(project_root)
    db_path = config.database.path

    # If relative, resolve relative to project root
    if not os.path.isabs(db_path):
        db_path = str(Path(project_root).resolve() / db_path)

    return db_path


def get_project_root() -> Path:
    """Get the resolved project root from config."""
    config = get_config()
    return Path(config.project.root).resolve()

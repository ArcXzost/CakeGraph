"""
Pydantic models for all graph node types.

Each model corresponds to a KuzuDB node table. The `node_id` field
is the primary key, computed as xxhash64(node_type + ":" + fqn_or_path).
"""

from __future__ import annotations


import xxhash
from pydantic import BaseModel, Field


def make_node_id(node_type: str, fqn: str) -> str:
    """
    Compute a stable node ID via xxhash64.

    Encode explicitly: xxhash <4 silently accepted `str` and encoded it as
    UTF-8, but 4.0 raises TypeError instead. Because that exception surfaced
    inside per-file extraction -- where failures are caught and downgraded to
    warnings -- a fresh install indexed every file, hashed none of them, and
    reported "0 nodes" with a success tick. The digest is unchanged: hashing
    `s` and `s.encode("utf-8")` produce identical values, so existing graphs
    keep their node IDs.
    """
    return xxhash.xxh64(f"{node_type}:{fqn}".encode()).hexdigest()


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------
class GraphNode(BaseModel):
    """Base model for all graph nodes."""

    node_id: str = ""
    node_type: str = ""

    def compute_id(self, fqn: str) -> str:
        self.node_id = make_node_id(self.node_type, fqn)
        return self.node_id


# ---------------------------------------------------------------------------
# File
# ---------------------------------------------------------------------------
class FileNode(GraphNode):
    node_type: str = "File"
    path: str = ""
    relative_path: str = ""
    file_type: str = ""  # controller, model, view, config, etc.
    file_hash: str = ""
    lines: int = 0
    last_indexed: str = ""


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------
class ControllerNode(GraphNode):
    node_type: str = "Controller"
    name: str = ""  # e.g. "ArticlesController"
    fqn: str = ""  # e.g. "App\\Controller\\ArticlesController"
    file_path: str = ""
    prefix: str = ""  # e.g. "Admin" for prefix routing
    plugin: str = ""
    parent_class: str = ""


# ---------------------------------------------------------------------------
# Action
# ---------------------------------------------------------------------------
class ActionNode(GraphNode):
    node_type: str = "Action"
    name: str = ""  # e.g. "index"
    controller_fqn: str = ""
    http_methods: list[str] = Field(default_factory=list)
    route_path: str = ""
    template_path: str = ""
    parameters: list[str] = Field(default_factory=list)
    is_public: bool = True


# ---------------------------------------------------------------------------
# ORM Table (Model)
# ---------------------------------------------------------------------------
class OrmTableNode(GraphNode):
    node_type: str = "OrmTable"
    name: str = ""  # e.g. "ArticlesTable"
    fqn: str = ""
    db_table_name: str = ""  # e.g. "articles"
    entity_class: str = ""
    file_path: str = ""
    plugin: str = ""
    display_field: str = ""
    primary_key: str = "id"


# ---------------------------------------------------------------------------
# Entity
# ---------------------------------------------------------------------------
class EntityNode(GraphNode):
    node_type: str = "Entity"
    name: str = ""
    fqn: str = ""
    table_fqn: str = ""
    file_path: str = ""
    accessible_fields: list[str] = Field(default_factory=list)
    hidden_fields: list[str] = Field(default_factory=list)
    virtual_fields: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Behavior
# ---------------------------------------------------------------------------
class BehaviorNode(GraphNode):
    node_type: str = "Behavior"
    name: str = ""  # e.g. "TimestampBehavior"
    fqn: str = ""
    file_path: str = ""
    config_defaults: dict = Field(default_factory=dict)
    implemented_finders: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Component
# ---------------------------------------------------------------------------
class ComponentNode(GraphNode):
    node_type: str = "Component"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    config_defaults: dict = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------
class HelperNode(GraphNode):
    node_type: str = "Helper"
    name: str = ""
    fqn: str = ""
    file_path: str = ""


# ---------------------------------------------------------------------------
# ViewTemplate
# ---------------------------------------------------------------------------
class ViewTemplateNode(GraphNode):
    node_type: str = "ViewTemplate"
    name: str = ""
    path: str = ""
    template_vars: list[str] = Field(default_factory=list)
    helpers_used: list[str] = Field(default_factory=list)
    elements_used: list[str] = Field(default_factory=list)
    extends_layout: str = ""


# ---------------------------------------------------------------------------
# Element
# ---------------------------------------------------------------------------
class ElementNode(GraphNode):
    node_type: str = "Element"
    name: str = ""
    path: str = ""
    template_vars: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------
class RouteNode(GraphNode):
    node_type: str = "Route"
    path: str = ""  # URL path pattern
    http_method: str = "GET"
    controller: str = ""
    action: str = ""
    plugin: str = ""
    prefix: str = ""
    is_convention: bool = True  # True if convention-based, False if explicit


# ---------------------------------------------------------------------------
# Plugin
# ---------------------------------------------------------------------------
class PluginNode(GraphNode):
    node_type: str = "Plugin"
    name: str = ""  # e.g. "DebugKit"
    namespace: str = ""
    path: str = ""
    is_loaded: bool = True


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
class MiddlewareNode(GraphNode):
    node_type: str = "Middleware"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    priority: int = 0


# ---------------------------------------------------------------------------
# Event
# ---------------------------------------------------------------------------
class EventNode(GraphNode):
    node_type: str = "Event"
    name: str = ""  # e.g. "Model.beforeSave"
    event_type: str = ""  # model, controller, view
    file_path: str = ""


# ---------------------------------------------------------------------------
# Method
# ---------------------------------------------------------------------------
class MethodNode(GraphNode):
    node_type: str = "Method"
    name: str = ""
    fqn: str = ""  # Class::method
    file_path: str = ""
    class_name: str = ""
    visibility: str = "public"
    is_static: bool = False
    return_type: str = ""
    parameters: list[str] = Field(default_factory=list)
    docblock: str = ""
    start_line: int = 0
    end_line: int = 0
    complexity: int = 0
    # Populated by `phpkg summarize`, never by extraction -- defaulting to ""
    # here is deliberate: a changed method is DETACH DELETEd and recreated by
    # the normal purge/reinsert flow, which naturally clears any prior summary
    # and is exactly the "needs re-summarizing" signal the summarizer queries on.
    summary: str = ""


# ---------------------------------------------------------------------------
# Cell
# ---------------------------------------------------------------------------
class CellNode(GraphNode):
    node_type: str = "Cell"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    template_path: str = ""


# ---------------------------------------------------------------------------
# Command
# ---------------------------------------------------------------------------
class CommandNode(GraphNode):
    node_type: str = "Command"
    name: str = ""  # CLI command name e.g. "bake"
    fqn: str = ""
    file_path: str = ""
    description: str = ""


# ---------------------------------------------------------------------------
# TestCase
# ---------------------------------------------------------------------------
class TestCaseNode(GraphNode):
    node_type: str = "TestCase"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    test_type: str = ""  # unit, integration, controller
    fixtures: list[str] = Field(default_factory=list)
    subject_fqn: str = ""  # what is being tested


# ---------------------------------------------------------------------------
# Community (written by community detection pass)
# ---------------------------------------------------------------------------
class CommunityNode(GraphNode):
    node_type: str = "Community"
    community_id: int = 0
    label: str = ""
    description: str = ""
    member_count: int = 0
    cohesion: float = 0.0
    keywords: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# CakePHP 2-specific node types
# ---------------------------------------------------------------------------
class ModelNode(GraphNode):
    """CakePHP 2 Model (app/Model/*.php, extends AppModel)."""

    node_type: str = "Model"
    name: str = ""  # e.g. "Margin"
    fqn: str = ""  # Fully qualified class name
    file_path: str = ""
    db_table_name: str = ""  # Convention: plural underscored
    display_field: str = ""
    primary_key: str = "id"
    plugin: str = ""


class ShellNode(GraphNode):
    """CakePHP 2 Shell (app/Console/Command/*.php, extends Shell)."""

    node_type: str = "Shell"
    name: str = ""  # e.g. "MyShell"
    fqn: str = ""
    file_path: str = ""
    uses_tasks: list[str] = Field(default_factory=list)


class TaskNode(GraphNode):
    """CakePHP 2 Shell Task (app/Console/Command/Task/*.php)."""

    node_type: str = "Task"
    name: str = ""
    fqn: str = ""
    file_path: str = ""


# ---------------------------------------------------------------------------
# Shared across stacks
# ---------------------------------------------------------------------------
class DbTableNode(GraphNode):
    """
    A *physical* database table.

    This is the join point between the CakePHP and Laravel graphs. Both apps
    front the same schema -- in the codebase this was built against, 594 tables are referenced from
    both sides -- and the table name is the only identifier they agree on.
    Deliberately NOT namespaced per repo.
    """

    node_type: str = "DbTable"
    name: str = ""
    referenced_by_cake: bool = False
    referenced_by_laravel: bool = False


class ModuleNode(GraphNode):
    """
    A domain module (CompanyManagement, Modules/ProductManagement, ...).

    Deliberately does NOT model a `description` field even though the DB
    column exists (added via migration in schema.py). Module is a shared,
    non-purged node -- every file in the module re-MERGEs it on each reindex,
    so if `description` were part of this model (with its Pydantic default of
    `""`), a routine reindex of any single file would silently overwrite the
    Pass 2 summary via the normal write_nodes -> MERGE...SET path. Instead
    `phpkg.indexer.summarize` sets it with a standalone `SET` outside the
    extractor pipeline entirely, the same way `source_key` is added to props
    after model_dump() rather than living on the model.
    """

    node_type: str = "Module"
    name: str = ""
    path: str = ""
    stack: str = ""


# ---------------------------------------------------------------------------
# Laravel
# ---------------------------------------------------------------------------
class LaravelControllerNode(GraphNode):
    node_type: str = "LaravelController"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    namespace: str = ""
    module: str = ""
    parent_class: str = ""


class LaravelModelNode(GraphNode):
    node_type: str = "LaravelModel"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    namespace: str = ""
    module: str = ""
    db_table_name: str = ""
    primary_key: str = ""
    fillable: list[str] = Field(default_factory=list)
    timestamps: bool = True


class RepositoryNode(GraphNode):
    node_type: str = "Repository"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    namespace: str = ""
    module: str = ""


class ServiceNode(GraphNode):
    node_type: str = "Service"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    namespace: str = ""
    module: str = ""


class ServiceProviderNode(GraphNode):
    node_type: str = "ServiceProvider"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    namespace: str = ""


class RouteFileNode(GraphNode):
    """
    One routes/*.php file.

    Carries the middleware and namespace RouteServiceProvider attached to it,
    which is what makes the legacy 'Controller@method' route strings in this
    codebase resolvable to a concrete class.
    """

    node_type: str = "RouteFile"
    name: str = ""
    file_path: str = ""
    middleware: list[str] = Field(default_factory=list)
    route_namespace: str = ""
    prefix: str = ""


class LaravelRouteNode(GraphNode):
    node_type: str = "LaravelRoute"
    name: str = ""
    uri: str = ""
    http_methods: list[str] = Field(default_factory=list)
    route_name: str = ""
    action_string: str = ""
    middleware: list[str] = Field(default_factory=list)
    is_closure: bool = False
    file_path: str = ""
    start_line: int = 0


class FormRequestNode(GraphNode):
    node_type: str = "FormRequest"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    namespace: str = ""


class ObserverNode(GraphNode):
    node_type: str = "Observer"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    namespace: str = ""


class ArtisanCommandNode(GraphNode):
    node_type: str = "ArtisanCommand"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    signature: str = ""


class LaravelMiddlewareNode(GraphNode):
    node_type: str = "LaravelMiddleware"
    name: str = ""
    fqn: str = ""
    file_path: str = ""
    alias: str = ""


class FacadeNode(GraphNode):
    node_type: str = "Facade"
    name: str = ""
    accessor: str = ""
    concrete_fqn: str = ""

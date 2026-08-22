"""
Pydantic models for all graph relationship (edge) types.

Each model corresponds to a KuzuDB relationship table.
"""

from __future__ import annotations


from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------
class GraphEdge(BaseModel):
    """Base model for all graph edges."""

    from_id: str = ""
    to_id: str = ""
    edge_type: str = ""
    # Optional endpoint label hints. Kuzu needs concrete labels on both ends of
    # a MERGE; when the extractor already knows them, supplying them here lets
    # GraphWriter batch the edge instead of looking the label up per node.
    # Stripped before the edge is written.
    from_label: str = ""
    to_label: str = ""


# ---------------------------------------------------------------------------
# File relationships
# ---------------------------------------------------------------------------
class ContainsEdge(GraphEdge):
    """File CONTAINS a class/method/etc."""

    edge_type: str = "CONTAINS"


class DefinesClassEdge(GraphEdge):
    """File DEFINES_CLASS a Controller/Table/etc."""

    edge_type: str = "DEFINES_CLASS"


# ---------------------------------------------------------------------------
# Class hierarchy
# ---------------------------------------------------------------------------
class ExtendsEdge(GraphEdge):
    """Class EXTENDS another class."""

    edge_type: str = "EXTENDS"
    parent_fqn: str = ""


class ImplementsEdge(GraphEdge):
    """Class IMPLEMENTS an interface."""

    edge_type: str = "IMPLEMENTS"


# ---------------------------------------------------------------------------
# Controller relationships
# ---------------------------------------------------------------------------
class HasActionEdge(GraphEdge):
    """Controller HAS_ACTION."""

    edge_type: str = "HAS_ACTION"


class HandlesRouteEdge(GraphEdge):
    """Action HANDLES_ROUTE."""

    edge_type: str = "HANDLES_ROUTE"


class RendersTemplateEdge(GraphEdge):
    """Action RENDERS_TEMPLATE."""

    edge_type: str = "RENDERS_TEMPLATE"


class UsesComponentEdge(GraphEdge):
    """Controller USES_COMPONENT."""

    edge_type: str = "USES_COMPONENT"
    config: dict = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# ORM relationships
# ---------------------------------------------------------------------------
class FetchesTableEdge(GraphEdge):
    """Controller/method FETCHES_TABLE (uses a model)."""

    edge_type: str = "FETCHES_TABLE"
    confidence: float = 1.0  # 0.1 for dynamic fetchTable($variable)


class HasAssociationEdge(GraphEdge):
    """OrmTable HAS_ASSOCIATION with another OrmTable."""

    edge_type: str = "HAS_ASSOCIATION"
    association_type: str = ""  # belongsTo, hasMany, hasOne, belongsToMany
    foreign_key: str = ""
    join_table: str = ""  # for belongsToMany
    conditions: dict = Field(default_factory=dict)


class HasEntityEdge(GraphEdge):
    """OrmTable HAS_ENTITY."""

    edge_type: str = "HAS_ENTITY"


class UsesBehaviorEdge(GraphEdge):
    """OrmTable USES_BEHAVIOR."""

    edge_type: str = "USES_BEHAVIOR"
    config: dict = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# View relationships
# ---------------------------------------------------------------------------
class IncludesElementEdge(GraphEdge):
    """ViewTemplate INCLUDES_ELEMENT."""

    edge_type: str = "INCLUDES_ELEMENT"


class UsesHelperEdge(GraphEdge):
    """ViewTemplate USES_HELPER."""

    edge_type: str = "USES_HELPER"


class ExtendsLayoutEdge(GraphEdge):
    """ViewTemplate EXTENDS_LAYOUT."""

    edge_type: str = "EXTENDS_LAYOUT"


# ---------------------------------------------------------------------------
# Method relationships
# ---------------------------------------------------------------------------
class HasMethodEdge(GraphEdge):
    """Class HAS_METHOD."""

    edge_type: str = "HAS_METHOD"


class CallsMethodEdge(GraphEdge):
    """Method CALLS_METHOD another method."""

    edge_type: str = "CALLS_METHOD"
    confidence: float = 1.0


# ---------------------------------------------------------------------------
# Event relationships
# ---------------------------------------------------------------------------
class DispatchesEventEdge(GraphEdge):
    """Method DISPATCHES_EVENT."""

    edge_type: str = "DISPATCHES_EVENT"


class ListensToEventEdge(GraphEdge):
    """Method LISTENS_TO_EVENT."""

    edge_type: str = "LISTENS_TO_EVENT"


# ---------------------------------------------------------------------------
# Plugin relationships
# ---------------------------------------------------------------------------
class BelongsToPluginEdge(GraphEdge):
    """Any node BELONGS_TO_PLUGIN."""

    edge_type: str = "BELONGS_TO_PLUGIN"


# ---------------------------------------------------------------------------
# Community
# ---------------------------------------------------------------------------
class InCommunityEdge(GraphEdge):
    """Node IN_COMMUNITY."""

    edge_type: str = "IN_COMMUNITY"


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
class AppliesMiddlewareEdge(GraphEdge):
    """Route/Controller APPLIES_MIDDLEWARE."""

    edge_type: str = "APPLIES_MIDDLEWARE"
    scope: str = ""  # global, route, controller


# ---------------------------------------------------------------------------
# CakePHP 2-specific relationships
# ---------------------------------------------------------------------------
class UsesComponentArrayEdge(GraphEdge):
    """Controller USES_COMPONENT (CakePHP 2 $components array syntax)."""

    edge_type: str = "USES_COMPONENT_ARRAY"
    config: dict = Field(default_factory=dict)


class UsesHelperArrayEdge(GraphEdge):
    """Controller USES_HELPER (CakePHP 2 $helpers array syntax)."""

    edge_type: str = "USES_HELPER_ARRAY"


class UsesBehaviorArrayEdge(GraphEdge):
    """Model USES_BEHAVIOR (CakePHP 2 $actsAs array syntax)."""

    edge_type: str = "USES_BEHAVIOR_ARRAY"
    config: dict = Field(default_factory=dict)


class HasShellTaskEdge(GraphEdge):
    """Shell HAS_TASK."""

    edge_type: str = "HAS_SHELL_TASK"


# ---------------------------------------------------------------------------
# Laravel relationships
# ---------------------------------------------------------------------------
class RegistersRouteFileEdge(GraphEdge):
    """ServiceProvider ->group(base_path('routes/x.php')) a RouteFile."""

    edge_type: str = "REGISTERS_ROUTE_FILE"
    middleware: str = ""
    route_namespace: str = ""


class DeclaresRouteEdge(GraphEdge):
    """RouteFile declares a LaravelRoute."""

    edge_type: str = "DECLARES_ROUTE"


class RouteToActionEdge(GraphEdge):
    """LaravelRoute resolves to a controller Method."""

    edge_type: str = "ROUTE_TO_ACTION"
    confidence: float = 1.0


class ResolvesFromContainerEdge(GraphEdge):
    """Method calls app(Foo::class) / resolve(Foo::class)."""

    edge_type: str = "RESOLVES_FROM_CONTAINER"
    confidence: float = 1.0
    via: str = ""  # "app" | "resolve" | "make"


class InjectsEdge(GraphEdge):
    """Class receives a dependency via constructor/method injection."""

    edge_type: str = "INJECTS"
    param_name: str = ""


class BindsEdge(GraphEdge):
    """ServiceProvider binds an abstract to a concrete in the container."""

    edge_type: str = "BINDS"
    abstract: str = ""
    is_singleton: bool = False


class HasRelationEdge(GraphEdge):
    """Eloquent relation between two LaravelModels."""

    edge_type: str = "HAS_RELATION"
    relation_type: str = ""
    foreign_key: str = ""
    local_key: str = ""
    pivot_table: str = ""


class UsesFacadeEdge(GraphEdge):
    edge_type: str = "USES_FACADE"


class ValidatesWithEdge(GraphEdge):
    edge_type: str = "VALIDATES_WITH"


class ObservesEdge(GraphEdge):
    edge_type: str = "OBSERVES"


class AppliesLaravelMiddlewareEdge(GraphEdge):
    edge_type: str = "APPLIES_LARAVEL_MIDDLEWARE"
    scope: str = ""


class InModuleEdge(GraphEdge):
    """Class belongs to a domain module (CompanyManagement, Modules/*, ...)."""

    edge_type: str = "IN_MODULE"


# ---------------------------------------------------------------------------
# Shared: the DbTable join between the CakePHP and Laravel graphs
# ---------------------------------------------------------------------------
class MapsToTableEdge(GraphEdge):
    """A Model/OrmTable/LaravelModel maps to a physical database table."""

    edge_type: str = "MAPS_TO_TABLE"
    source: str = ""  # "$table" | "useTable" | "inflected" | "DbTables const"


class ReadsTableEdge(GraphEdge):
    edge_type: str = "READS_TABLE"
    confidence: float = 1.0
    via: str = ""  # "DB::table" | "Model::query" | "join"


class WritesTableEdge(GraphEdge):
    edge_type: str = "WRITES_TABLE"
    confidence: float = 1.0
    via: str = ""

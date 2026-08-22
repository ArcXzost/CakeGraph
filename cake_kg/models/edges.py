"""
Pydantic models for all graph relationship (edge) types.

Each model corresponds to a KuzuDB relationship table.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------
class GraphEdge(BaseModel):
    """Base model for all graph edges."""

    from_id: str = ""
    to_id: str = ""
    edge_type: str = ""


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

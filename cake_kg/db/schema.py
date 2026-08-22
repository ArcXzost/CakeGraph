"""
KuzuDB schema DDL.

Creates all 18 node tables, 21 relationship tables, and 4 FTS indexes.
Embedding columns are added later via ALTER TABLE (Phase 8) when
--embeddings is passed to the indexer.
"""

from __future__ import annotations

import kuzu

EMBED_DIM = 2048  # nvidia/llama-nemotron-embed-1b-v2 full Matryoshka dim


# ---------------------------------------------------------------------------
# Node table DDL
# ---------------------------------------------------------------------------
NODE_TABLES: list[str] = [
    # File
    """
    CREATE NODE TABLE IF NOT EXISTS File (
        node_id STRING PRIMARY KEY,
        path STRING,
        relative_path STRING,
        file_type STRING,
        file_hash STRING,
        lines INT64,
        last_indexed STRING
    )
    """,
    # Controller
    """
    CREATE NODE TABLE IF NOT EXISTS Controller (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        prefix STRING,
        plugin STRING,
        parent_class STRING
    )
    """,
    # Action
    """
    CREATE NODE TABLE IF NOT EXISTS Action (
        node_id STRING PRIMARY KEY,
        name STRING,
        controller_fqn STRING,
        http_methods STRING[],
        route_path STRING,
        template_path STRING,
        parameters STRING[],
        is_public BOOLEAN
    )
    """,
    # OrmTable (Model for CakePHP 3+)
    """
    CREATE NODE TABLE IF NOT EXISTS OrmTable (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        db_table_name STRING,
        entity_class STRING,
        file_path STRING,
        plugin STRING,
        display_field STRING,
        primary_key STRING
    )
    """,
    # Entity
    """
    CREATE NODE TABLE IF NOT EXISTS Entity (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        table_fqn STRING,
        file_path STRING,
        accessible_fields STRING[],
        hidden_fields STRING[],
        virtual_fields STRING[]
    )
    """,
    # Behavior
    """
    CREATE NODE TABLE IF NOT EXISTS Behavior (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        config_defaults STRING,
        implemented_finders STRING[]
    )
    """,
    # Component
    """
    CREATE NODE TABLE IF NOT EXISTS Component (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        config_defaults STRING
    )
    """,
    # Helper
    """
    CREATE NODE TABLE IF NOT EXISTS Helper (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING
    )
    """,
    # ViewTemplate
    """
    CREATE NODE TABLE IF NOT EXISTS ViewTemplate (
        node_id STRING PRIMARY KEY,
        name STRING,
        path STRING,
        template_vars STRING[],
        helpers_used STRING[],
        elements_used STRING[],
        extends_layout STRING
    )
    """,
    # Element
    """
    CREATE NODE TABLE IF NOT EXISTS Element (
        node_id STRING PRIMARY KEY,
        name STRING,
        path STRING,
        template_vars STRING[]
    )
    """,
    # Route
    """
    CREATE NODE TABLE IF NOT EXISTS Route (
        node_id STRING PRIMARY KEY,
        path STRING,
        http_method STRING,
        controller STRING,
        action STRING,
        plugin STRING,
        prefix STRING,
        is_convention BOOLEAN
    )
    """,
    # Plugin
    """
    CREATE NODE TABLE IF NOT EXISTS Plugin (
        node_id STRING PRIMARY KEY,
        name STRING,
        namespace STRING,
        path STRING,
        is_loaded BOOLEAN
    )
    """,
    # Middleware
    """
    CREATE NODE TABLE IF NOT EXISTS Middleware (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        priority INT64
    )
    """,
    # Event
    """
    CREATE NODE TABLE IF NOT EXISTS Event (
        node_id STRING PRIMARY KEY,
        name STRING,
        event_type STRING,
        file_path STRING
    )
    """,
    # Method
    """
    CREATE NODE TABLE IF NOT EXISTS Method (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        class_name STRING,
        visibility STRING,
        is_static BOOLEAN,
        return_type STRING,
        parameters STRING[],
        docblock STRING,
        start_line INT64,
        end_line INT64,
        complexity INT64
    )
    """,
    # Cell
    """
    CREATE NODE TABLE IF NOT EXISTS Cell (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        template_path STRING
    )
    """,
    # Command
    """
    CREATE NODE TABLE IF NOT EXISTS Command (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        description STRING
    )
    """,
    # TestCase
    """
    CREATE NODE TABLE IF NOT EXISTS TestCase (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        test_type STRING,
        fixtures STRING[],
        subject_fqn STRING
    )
    """,
    # Community
    """
    CREATE NODE TABLE IF NOT EXISTS Community (
        node_id STRING PRIMARY KEY,
        community_id INT64,
        label STRING,
        description STRING,
        member_count INT64,
        cohesion DOUBLE,
        keywords STRING[]
    )
    """,
    # --- CakePHP 2-specific node tables ---
    # Model (CakePHP 2: app/Model/*.php, extends AppModel)
    """
    CREATE NODE TABLE IF NOT EXISTS Model (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        db_table_name STRING,
        display_field STRING,
        primary_key STRING,
        plugin STRING
    )
    """,
    # Shell (CakePHP 2: app/Console/Command/*.php, extends Shell)
    """
    CREATE NODE TABLE IF NOT EXISTS Shell (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        uses_tasks STRING[]
    )
    """,
    # Task (CakePHP 2: app/Console/Command/Task/*.php, extends ShellTask)
    """
    CREATE NODE TABLE IF NOT EXISTS Task (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING
    )
    """,
]


# ---------------------------------------------------------------------------
# Relationship table DDL
# ---------------------------------------------------------------------------
REL_TABLES: list[str] = [
    # File → *
    "CREATE REL TABLE IF NOT EXISTS CONTAINS (FROM File TO Controller | OrmTable | Model | Entity | Behavior | Component | Helper | ViewTemplate | Element | Middleware | Cell | Command | Shell | Task | TestCase, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS DEFINES_CLASS (FROM File TO Controller | OrmTable | Model | Entity | Behavior | Component | Helper | Middleware | Cell | Command | Shell | Task | TestCase, MANY_MANY)",
    # Class hierarchy
    "CREATE REL TABLE IF NOT EXISTS EXTENDS (FROM Controller | OrmTable | Model | Entity | Behavior | Component | Helper | Middleware | Cell | Command | Shell | Task | TestCase TO Controller | OrmTable | Model | Entity | Behavior | Component | Helper | Middleware | Cell | Command | Shell | Task | TestCase, parent_fqn STRING, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS IMPLEMENTS (FROM Controller | OrmTable | Model | Entity | Behavior | Component | Helper | Middleware TO Controller | OrmTable | Model | Entity | Behavior | Component | Helper | Middleware, MANY_MANY)",
    # Controller relationships
    "CREATE REL TABLE IF NOT EXISTS HAS_ACTION (FROM Controller TO Action, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS HANDLES_ROUTE (FROM Action TO Route, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS RENDERS_TEMPLATE (FROM Action TO ViewTemplate, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS USES_COMPONENT (FROM Controller TO Component, config STRING, MANY_MANY)",
    # CakePHP 2 array-based declarations
    "CREATE REL TABLE IF NOT EXISTS USES_COMPONENT_ARRAY (FROM Controller TO Component, config STRING, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS USES_HELPER_ARRAY (FROM Controller TO Helper, MANY_MANY)",
    # ORM relationships
    "CREATE REL TABLE IF NOT EXISTS FETCHES_TABLE (FROM Controller | Action | Method | Model TO OrmTable | Model, confidence DOUBLE, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS HAS_ASSOCIATION (FROM OrmTable | Model TO OrmTable | Model, association_type STRING, foreign_key STRING, join_table STRING, conditions STRING, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS HAS_ENTITY (FROM OrmTable TO Entity, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS USES_BEHAVIOR (FROM OrmTable | Model TO Behavior, config STRING, MANY_MANY)",
    # CakePHP 2 array-based behavior declaration
    "CREATE REL TABLE IF NOT EXISTS USES_BEHAVIOR_ARRAY (FROM Model TO Behavior, config STRING, MANY_MANY)",
    # View relationships
    "CREATE REL TABLE IF NOT EXISTS INCLUDES_ELEMENT (FROM ViewTemplate TO Element, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS USES_HELPER (FROM ViewTemplate TO Helper, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS EXTENDS_LAYOUT (FROM ViewTemplate TO ViewTemplate, MANY_MANY)",
    # Method relationships
    "CREATE REL TABLE IF NOT EXISTS HAS_METHOD (FROM Controller | OrmTable | Model | Entity | Behavior | Component | Helper | Middleware | Cell | Command | Shell | Task | TestCase TO Method, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS CALLS_METHOD (FROM Method TO Method, confidence DOUBLE, MANY_MANY)",
    # Event relationships
    "CREATE REL TABLE IF NOT EXISTS DISPATCHES_EVENT (FROM Method TO Event, MANY_MANY)",
    "CREATE REL TABLE IF NOT EXISTS LISTENS_TO_EVENT (FROM Method TO Event, MANY_MANY)",
    # Plugin
    "CREATE REL TABLE IF NOT EXISTS BELONGS_TO_PLUGIN (FROM Controller | OrmTable | Model | Entity | Behavior | Component | Helper | ViewTemplate | Shell | Task TO Plugin, MANY_MANY)",
    # Community
    "CREATE REL TABLE IF NOT EXISTS IN_COMMUNITY (FROM Controller | OrmTable | Model | Action | Behavior | Component | Helper | Method TO Community, MANY_MANY)",
    # Middleware
    "CREATE REL TABLE IF NOT EXISTS APPLIES_MIDDLEWARE (FROM Route | Controller TO Middleware, scope STRING, MANY_MANY)",
    # Shell / Task
    "CREATE REL TABLE IF NOT EXISTS HAS_SHELL_TASK (FROM Shell TO Task, MANY_MANY)",
]


# ---------------------------------------------------------------------------
# FTS indexes
# ---------------------------------------------------------------------------
FTS_INDEXES: list[str] = [
    "CALL create_fts_index('Method', 'fts_method', ['name', 'docblock', 'file_path'])",
    "CALL create_fts_index('Action', 'fts_action', ['name', 'controller_fqn', 'route_path'])",
    "CALL create_fts_index('OrmTable', 'fts_table', ['name', 'db_table_name', 'fqn'])",
    "CALL create_fts_index('Controller', 'fts_controller', ['name', 'fqn'])",
    # CakePHP 2 types
    "CALL create_fts_index('Model', 'fts_model', ['name', 'fqn', 'db_table_name'])",
    "CALL create_fts_index('Shell', 'fts_shell', ['name', 'fqn'])",
    "CALL create_fts_index('Task', 'fts_task', ['name', 'fqn'])",
]


# ---------------------------------------------------------------------------
# Schema initialization
# ---------------------------------------------------------------------------
def init_schema(conn: kuzu.Connection) -> None:
    """
    Execute all DDL statements to create the full graph schema.

    Safe to call multiple times — uses IF NOT EXISTS.
    """
    # Create node tables
    for ddl in NODE_TABLES:
        conn.execute(ddl.strip())

    # Create relationship tables
    for ddl in REL_TABLES:
        try:
            conn.execute(ddl.strip())
        except Exception:
            pass  # relationship table already exists

    # Schema migrations for existing databases
    for alter in [
        "ALTER TABLE Shell ADD uses_tasks STRING[]",
    ]:
        try:
            conn.execute(alter)
        except Exception:
            pass  # column may already exist

    # Create FTS indexes
    for fts in FTS_INDEXES:
        try:
            conn.execute(fts.strip())
        except Exception:
            pass  # FTS index already exists


def add_embedding_columns(conn: kuzu.Connection) -> None:
    """
    Add embedding columns to searchable node tables.

    Called only when --embeddings flag is passed. Idempotent.
    """
    for node_type in [
        "Method",
        "Action",
        "OrmTable",
        "Controller",
        "Behavior",
        "Component",
        "Model",
        "Shell",
        "Task",
    ]:
        try:
            conn.execute(f"ALTER TABLE {node_type} ADD embedding FLOAT[{EMBED_DIM}]")
        except Exception:
            pass  # column already exists on re-index

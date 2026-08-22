"""
KuzuDB schema DDL.

Creates the node tables, relationship tables and FTS indexes for both
supported stacks (CakePHP 2/3+ and Laravel), plus the shared DbTable
node that joins them.

Relationship DDL is *generated* from REL_SPECS rather than hand-written.
Kuzu has no multi-label endpoint syntax -- `FROM A | B TO C` is a parser
error -- so each (from_label, to_label) pair must be emitted explicitly as
`FROM A TO C, FROM B TO C`. Writing that by hand is what silently cost us
11 of 26 relationship tables.

Embedding columns are added later via ALTER TABLE when --embeddings is
passed to the indexer.
"""

from __future__ import annotations

import logging
import re

import kuzu

logger = logging.getLogger(__name__)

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
    # --- Shared across stacks -------------------------------------------------
    # DbTable: a *physical* database table. This is the join point between the
    # CakePHP and Laravel graphs -- both stacks front the same schema, so a
    # table name is the only identifier they genuinely agree on.
    """
    CREATE NODE TABLE IF NOT EXISTS DbTable (
        node_id STRING PRIMARY KEY,
        name STRING,
        referenced_by_cake BOOLEAN,
        referenced_by_laravel BOOLEAN
    )
    """,
    # --- Laravel-specific node tables ----------------------------------------
    """
    CREATE NODE TABLE IF NOT EXISTS LaravelController (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        namespace STRING,
        module STRING,
        parent_class STRING
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS LaravelModel (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        namespace STRING,
        module STRING,
        db_table_name STRING,
        primary_key STRING,
        fillable STRING[],
        timestamps BOOLEAN
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS Repository (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        namespace STRING,
        module STRING
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS Service (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        namespace STRING,
        module STRING
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS ServiceProvider (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        namespace STRING
    )
    """,
    # A single `routes/*.php` file. Carries the middleware + namespace that
    # RouteServiceProvider attached to it, which is what makes the legacy
    # 'Controller@method' route strings resolvable.
    """
    CREATE NODE TABLE IF NOT EXISTS RouteFile (
        node_id STRING PRIMARY KEY,
        name STRING,
        file_path STRING,
        middleware STRING[],
        route_namespace STRING,
        prefix STRING
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS LaravelRoute (
        node_id STRING PRIMARY KEY,
        name STRING,
        uri STRING,
        http_methods STRING[],
        route_name STRING,
        action_string STRING,
        middleware STRING[],
        is_closure BOOLEAN,
        file_path STRING,
        start_line INT64
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS FormRequest (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        namespace STRING
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS Observer (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        namespace STRING
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS ArtisanCommand (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        signature STRING
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS LaravelMiddleware (
        node_id STRING PRIMARY KEY,
        name STRING,
        fqn STRING,
        file_path STRING,
        alias STRING
    )
    """,
    """
    CREATE NODE TABLE IF NOT EXISTS Facade (
        node_id STRING PRIMARY KEY,
        name STRING,
        accessor STRING,
        concrete_fqn STRING
    )
    """,
    # A domain module (CompanyManagement, TransactionManagement, Modules/*, ...)
    """
    CREATE NODE TABLE IF NOT EXISTS Module (
        node_id STRING PRIMARY KEY,
        name STRING,
        path STRING,
        stack STRING
    )
    """,
]


# ---------------------------------------------------------------------------
# Relationship table DDL
# ---------------------------------------------------------------------------
# Label groups. Keep these tight -- every (from, to) pair becomes its own
# internal Kuzu table, so a careless cross product is expensive.

# CakePHP class-like node labels that can own methods.
CAKE_CLASSISH = [
    "Controller", "OrmTable", "Model", "Entity", "Behavior", "Component",
    "Helper", "Middleware", "Cell", "Command", "Shell", "Task", "TestCase",
]

# Laravel class-like node labels that can own methods.
LARAVEL_CLASSISH = [
    "LaravelController", "LaravelModel", "Repository", "Service",
    "ServiceProvider", "FormRequest", "Observer", "ArtisanCommand",
    "LaravelMiddleware",
]

ALL_CLASSISH = CAKE_CLASSISH + LARAVEL_CLASSISH

# Anything a File can declare.
CAKE_FILE_DECLARES = CAKE_CLASSISH + ["ViewTemplate", "Element"]
LARAVEL_FILE_DECLARES = LARAVEL_CLASSISH + ["RouteFile"]

# Callers of a table read/write. Both stacks funnel through Method.
TABLE_READERS = ["Method", "Repository", "Service", "LaravelModel", "Model", "OrmTable"]


def _pairs(from_labels: list[str], to_labels: list[str]) -> list[tuple[str, str]]:
    return [(f, t) for f in from_labels for t in to_labels]


def _same_label_pairs(labels: list[str]) -> list[tuple[str, str]]:
    """Inheritance is same-kind in practice (a Controller extends a Controller)."""
    return [(x, x) for x in labels]


# (rel_name, [(from_label, to_label), ...], "prop TYPE, prop TYPE" or "")
REL_SPECS: list[tuple[str, list[tuple[str, str]], str]] = [
    # --- structural, both stacks ------------------------------------------
    ("CONTAINS", _pairs(["File"], CAKE_FILE_DECLARES + LARAVEL_FILE_DECLARES), ""),
    ("DEFINES_CLASS", _pairs(["File"], ALL_CLASSISH), ""),
    ("EXTENDS", _same_label_pairs(ALL_CLASSISH), "parent_fqn STRING"),
    ("IMPLEMENTS", _same_label_pairs(ALL_CLASSISH), ""),
    ("HAS_METHOD", _pairs(ALL_CLASSISH, ["Method"]), ""),
    ("CALLS_METHOD", [("Method", "Method")], "confidence DOUBLE, call_line INT64"),
    ("IN_MODULE", _pairs(ALL_CLASSISH, ["Module"]), ""),

    # --- CakePHP ----------------------------------------------------------
    ("HAS_ACTION", [("Controller", "Action")], ""),
    ("HANDLES_ROUTE", [("Action", "Route")], ""),
    ("RENDERS_TEMPLATE", [("Action", "ViewTemplate")], ""),
    ("USES_COMPONENT", [("Controller", "Component")], "config STRING"),
    ("USES_COMPONENT_ARRAY", [("Controller", "Component")], "config STRING"),
    ("USES_HELPER_ARRAY", [("Controller", "Helper")], ""),
    ("FETCHES_TABLE",
     _pairs(["Controller", "Action", "Method", "Model"], ["OrmTable", "Model"]),
     "confidence DOUBLE"),
    ("HAS_ASSOCIATION",
     _pairs(["OrmTable", "Model"], ["OrmTable", "Model"]),
     "association_type STRING, foreign_key STRING, join_table STRING, conditions STRING"),
    ("HAS_ENTITY", [("OrmTable", "Entity")], ""),
    ("USES_BEHAVIOR", _pairs(["OrmTable", "Model"], ["Behavior"]), "config STRING"),
    ("USES_BEHAVIOR_ARRAY", [("Model", "Behavior")], "config STRING"),
    ("INCLUDES_ELEMENT", [("ViewTemplate", "Element")], ""),
    ("USES_HELPER", [("ViewTemplate", "Helper")], ""),
    ("EXTENDS_LAYOUT", [("ViewTemplate", "ViewTemplate")], ""),
    ("HAS_SHELL_TASK", [("Shell", "Task")], ""),
    ("BELONGS_TO_PLUGIN", _pairs(CAKE_CLASSISH + ["ViewTemplate"], ["Plugin"]), ""),
    ("APPLIES_MIDDLEWARE", _pairs(["Route", "Controller"], ["Middleware"]), "scope STRING"),

    # --- Laravel ----------------------------------------------------------
    # RouteServiceProvider -> routes/*.php, carrying middleware + namespace.
    ("REGISTERS_ROUTE_FILE", [("ServiceProvider", "RouteFile")],
     "middleware STRING, route_namespace STRING"),
    ("DECLARES_ROUTE", [("RouteFile", "LaravelRoute")], ""),
    # Resolved 'Controller@method' / [Controller::class, 'method'].
    ("ROUTE_TO_ACTION", _pairs(["LaravelRoute"], ["Method"]), "confidence DOUBLE"),
    # app(Foo::class) / resolve(Foo::class) -- the dominant wiring edge here.
    ("RESOLVES_FROM_CONTAINER",
     _pairs(["Method"], ["Service", "Repository", "LaravelModel", "Facade"]),
     "confidence DOUBLE, via STRING"),
    # Constructor / method parameter injection.
    ("INJECTS",
     _pairs(LARAVEL_CLASSISH, ["Service", "Repository", "LaravelModel"]),
     "param_name STRING"),
    # Explicit container bindings declared in a ServiceProvider.
    ("BINDS",
     _pairs(["ServiceProvider"], ["Service", "Repository", "LaravelModel", "Facade"]),
     "abstract STRING, is_singleton BOOLEAN"),
    ("HAS_RELATION",
     [("LaravelModel", "LaravelModel")],
     "relation_type STRING, foreign_key STRING, local_key STRING, pivot_table STRING"),
    ("USES_FACADE", _pairs(["Method"], ["Facade"]), ""),
    ("VALIDATES_WITH", _pairs(["Method"], ["FormRequest"]), ""),
    ("OBSERVES", [("Observer", "LaravelModel")], ""),
    ("APPLIES_LARAVEL_MIDDLEWARE",
     _pairs(["LaravelRoute", "RouteFile", "LaravelController"], ["LaravelMiddleware"]),
     "scope STRING"),

    # --- shared: the DbTable join ----------------------------------------
    # This is what makes cross-stack impact analysis possible. Both indexers
    # point at the same DbTable nodes (594 of the physical tables in this repo
    # are touched by both CakePHP and Laravel).
    ("MAPS_TO_TABLE",
     _pairs(["Model", "OrmTable", "LaravelModel"], ["DbTable"]),
     "source STRING"),
    ("READS_TABLE", _pairs(TABLE_READERS, ["DbTable"]),
     "confidence DOUBLE, via STRING"),
    ("WRITES_TABLE", _pairs(TABLE_READERS, ["DbTable"]),
     "confidence DOUBLE, via STRING"),

    # --- events -----------------------------------------------------------
    ("DISPATCHES_EVENT", [("Method", "Event")], ""),
    ("LISTENS_TO_EVENT", [("Method", "Event")], ""),

    # --- community --------------------------------------------------------
    ("IN_COMMUNITY",
     _pairs(ALL_CLASSISH + ["Action", "Method", "DbTable"], ["Community"]),
     ""),
]


# Nodes that are shared or derived rather than produced by one source file.
# These never get a source_key and are never purged on re-index.
SHARED_NODE_LABELS = {"DbTable", "Module", "Facade", "Community", "Plugin"}


def _rel_ddl(name: str, pairs: list[tuple[str, str]], props: str) -> str:
    """
    Build a single CREATE REL TABLE statement.

    Kuzu wants one `FROM x TO y` clause per endpoint pair; there is no
    multi-label `FROM a | b` form.
    """
    if not pairs:
        raise ValueError(f"relationship {name} declared with no endpoint pairs")
    # de-dupe while preserving order
    seen: set[tuple[str, str]] = set()
    clauses = []
    for f, t in pairs:
        if (f, t) in seen:
            continue
        seen.add((f, t))
        clauses.append(f"FROM {f} TO {t}")
    body = ", ".join(clauses)
    if props:
        body += f", {props}"
    return f"CREATE REL TABLE IF NOT EXISTS {name} ({body}, MANY_MANY)"


REL_TABLES: list[str] = [_rel_ddl(n, p, pr) for n, p, pr in REL_SPECS]

# Names only -- used by the schema self-check and by tests.
REL_TABLE_NAMES: list[str] = [n for n, _, _ in REL_SPECS]
NODE_TABLE_NAMES: list[str] = [
    ddl.split("IF NOT EXISTS")[1].split("(")[0].strip() for ddl in NODE_TABLES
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
class SchemaError(RuntimeError):
    """Raised when the graph schema could not be fully created."""


def _is_benign(exc: Exception) -> bool:
    """
    True only for errors that genuinely mean "this already exists".

    Everything else -- parser errors above all -- must surface. A swallowed
    parser exception is how 11 of 26 relationship tables silently went
    missing while the indexer reported success.
    """
    msg = str(exc).lower()
    return "already exists" in msg or "duplicate" in msg


def init_schema(conn: kuzu.Connection) -> None:
    """
    Execute all DDL statements to create the full graph schema.

    Safe to call multiple times -- uses IF NOT EXISTS. Raises SchemaError if
    any table could not be created, rather than continuing with a partial
    schema.
    """
    failures: list[str] = []

    for ddl in NODE_TABLES:
        try:
            conn.execute(ddl.strip())
        except Exception as e:  # noqa: BLE001 - reported below
            if not _is_benign(e):
                name = ddl.split("IF NOT EXISTS")[1].split("(")[0].strip()
                failures.append(f"node table {name}: {e}")

    for ddl in REL_TABLES:
        try:
            conn.execute(ddl.strip())
        except Exception as e:  # noqa: BLE001 - reported below
            if not _is_benign(e):
                name = ddl.split("IF NOT EXISTS")[1].split("(")[0].strip()
                failures.append(f"rel table {name}: {e}")

    if failures:
        raise SchemaError(
            f"{len(failures)} schema statement(s) failed:\n  - "
            + "\n  - ".join(failures)
        )

    # `source_key` ("<repo>:<relative/path.php>") records which file produced
    # each node. It is what makes incremental deletion possible: on re-index we
    # purge every node whose source file changed or vanished, then re-insert.
    # Without it, MERGE-only writes make the graph grow-only -- a renamed
    # method survives forever.
    for label in NODE_TABLE_NAMES:
        if label in SHARED_NODE_LABELS:
            continue
        try:
            conn.execute(f"ALTER TABLE {label} ADD source_key STRING")
        except Exception as e:  # noqa: BLE001
            if not _is_benign(e):
                logger.debug("source_key migration on %s: %s", label, e)

    # Other schema migrations for existing databases. Genuinely best-effort:
    # the column usually already exists.
    for alter in [
        "ALTER TABLE Shell ADD uses_tasks STRING[]",
        # `summary` IS on MethodNode (safe: Method is purge-then-recreate on
        # file change, so a stale summary is correctly cleared along with the
        # rest of the node -- see MethodNode's docstring). `Module.description`
        # is deliberately NOT on any model and is set only via a standalone
        # Cypher SET in phpkg.indexer.summarize, because Module is shared and
        # non-purged -- see ModuleNode's docstring for why that one must stay
        # off the extraction path entirely.
        "ALTER TABLE Method ADD summary STRING",
        "ALTER TABLE Module ADD description STRING",
    ]:
        try:
            conn.execute(alter)
        except Exception as e:  # noqa: BLE001
            logger.debug("migration skipped (%s): %s", alter, e)

    # NOTE: FTS indexes are deliberately NOT created here. See
    # build_fts_indexes() -- they must not exist during a bulk load.


def _fts_index_targets() -> list[tuple[str, str]]:
    """[(table, index_name), ...] parsed out of FTS_INDEXES."""
    out = []
    for stmt in FTS_INDEXES:
        parts = re.findall(r"'([^']+)'", stmt)
        if len(parts) >= 2:
            out.append((parts[0], parts[1]))
    return out


def drop_fts_indexes(conn: kuzu.Connection) -> int:
    """
    Remove FTS indexes before a bulk load.

    Kuzu 0.11.3 maintains an FTS index on write, and a batched
    `UNWIND ... MERGE ... SET` that touches an indexed column crashes the
    process with SIGBUS. Per-row MERGE on the same table is fine -- which is
    exactly why the original per-row writer never hit this while paying ~389x
    the write cost.

    Isolated with: full schema + FTS + batched UNWIND -> SIGBUS;
                   full schema + FTS + per-row MERGE  -> OK;
                   full schema, no FTS, batched UNWIND -> OK.

    So: drop before writing, rebuild after.
    """
    dropped = 0
    for table, index_name in _fts_index_targets():
        try:
            conn.execute(f"CALL drop_fts_index('{table}', '{index_name}')")
            dropped += 1
        except Exception as e:  # noqa: BLE001
            logger.debug("no FTS index to drop for %s.%s: %s", table, index_name, e)
    return dropped


def build_fts_indexes(conn: kuzu.Connection) -> list[str]:
    """
    (Re)build the FTS indexes after a bulk load.

    Returns the names of the indexes created. Idempotent: drops first.
    """
    drop_fts_indexes(conn)
    created: list[str] = []
    for stmt, (table, index_name) in zip(FTS_INDEXES, _fts_index_targets()):
        try:
            conn.execute(stmt.strip())
            created.append(index_name)
        except Exception as e:  # noqa: BLE001
            logger.warning("FTS index %s on %s not created: %s", index_name, table, e)
    return created


def verify_schema(conn: kuzu.Connection) -> dict[str, list[str]]:
    """
    Check that every declared table actually exists in the database.

    Returns {"missing_nodes": [...], "missing_rels": [...]}. An empty dict
    of empty lists means the schema is complete.
    """
    existing: set[str] = set()
    try:
        df = conn.execute("CALL show_tables() RETURN *").get_as_df()
        existing = set(df["name"].astype(str).tolist())
    except Exception as e:  # noqa: BLE001
        raise SchemaError(f"cannot enumerate tables: {e}") from e

    return {
        "missing_nodes": [n for n in NODE_TABLE_NAMES if n not in existing],
        "missing_rels": [n for n in REL_TABLE_NAMES if n not in existing],
    }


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

"""
Physical database table resolution for Laravel.

This is the highest-value Laravel resolver here, because two stacks
join on physical table names: 594 of the tables Laravel touches are also
touched by the CakePHP app. Getting these edges right is what makes
cross-stack impact analysis possible.

The codebase reaches tables three ways:

  protected $table = 'orders';              720 of 729 models
  DB::table(DbTables::TABLE_ORDERS)         320 sites, via a constants class
  Model::where(...)                         172 sites, table via the model

Eloquent relations are almost unused (97 across 729 models), so table-level
edges carry nearly all the data-flow signal here.
"""

from __future__ import annotations

import re
from typing import Any

from phpkg.indexer.parser import (
    Node,
    find_nodes_by_type,
    get_node_text,
)

# Query-builder terminators that mutate rather than read.
WRITE_METHODS = {
    "insert", "insertGetId", "insertOrIgnore", "update", "updateOrInsert",
    "updateOrCreate", "upsert", "delete", "truncate", "increment", "decrement",
    "create", "forceDelete", "save", "firstOrCreate",
}

_TABLE_PROP_RE = re.compile(
    r"protected\s+\$table\s*=\s*['\"]([A-Za-z0-9_]+)['\"]"
)
_PRIMARY_KEY_RE = re.compile(
    r"protected\s+\$primaryKey\s*=\s*['\"]([A-Za-z0-9_]+)['\"]"
)
_TIMESTAMPS_RE = re.compile(r"public\s+\$timestamps\s*=\s*(true|false)")
_FILLABLE_RE = re.compile(r"protected\s+\$fillable\s*=\s*\[([^\]]*)\]", re.DOTALL)

# const TABLE_ORDERS = 'orders';
_CONST_RE = re.compile(
    r"const\s+([A-Z][A-Z0-9_]*)\s*=\s*['\"]([A-Za-z0-9_]+)['\"]"
)

# DB::table('x')  |  DB::table(DbTables::TABLE_X)  |  DB::table(self::TABLE_X)
# Also covers the join family, which names its tables exactly the same way --
# `->leftJoin(DbTables::TABLE_ORDER_DETAILS, ...)`. Missing these loses most of
# the table graph in the report-heavy repositories.
_DB_TABLE_RE = re.compile(
    r"(?:"
    r"(?:DB|\\DB)::table"
    r"|->\s*(?:join|leftJoin|rightJoin|crossJoin|joinWhere|leftJoinWhere|joinSub|from)"
    r")\s*\(\s*(?:"
    r"['\"](?P<literal>[A-Za-z0-9_]+)(?:\s+as\s+\w+)?['\"]"
    r"|(?P<holder>[A-Za-z_][\w]*)::(?P<const>[A-Z][A-Z0-9_]*)"
    r")"
)
# DB::select / statement / insert / update / delete with raw SQL
_DB_RAW_RE = re.compile(
    r"(?:DB|\\DB)::(?P<op>select|statement|insert|update|delete|unprepared)\s*\(",
)
# Table names inside raw SQL strings.
_SQL_TABLE_RE = re.compile(
    r"\b(?:from|join|into|update)\s+`?([a-z_][a-z0-9_]{2,})`?", re.IGNORECASE
)
# A constant referenced anywhere in a concatenated SQL string.
_BARE_CONST_RE = re.compile(r"\b(?P<holder>[A-Za-z_][\w]*)::(?P<const>TABLE_[A-Z0-9_]+)\b")
# Model::where(...) / Model::find(...)
_MODEL_STATIC_RE = re.compile(
    r"\b(?P<model>[A-Z][A-Za-z0-9_]*)::(?P<method>where|find|findOrFail|all|"
    r"create|insert|update|destroy|query|firstWhere|updateOrCreate|whereIn)\s*\("
)


def parse_constants_class(source: str) -> dict[str, str]:
    """
    Extract `const NAME = 'value';` pairs from a constants class.

    Used for app/Constants/DbTables.php, which is how the repositories name
    their tables -- DB::table(DbTables::TABLE_ORDERS) is meaningless without it.
    """
    return {name: value for name, value in _CONST_RE.findall(source)}


def extract_model_table(class_source: str, class_name: str) -> tuple[str, str]:
    """
    Resolve a LaravelModel's physical table.

    Returns (table_name, source) where source is "$table" or "inflected".
    """
    m = _TABLE_PROP_RE.search(class_source)
    if m:
        return m.group(1), "$table"
    # Laravel's default: snake_case plural of the class name.
    return _snake_plural(class_name), "inflected"


def extract_model_meta(class_source: str) -> dict[str, Any]:
    """primaryKey / timestamps / fillable off a model class body."""
    pk = _PRIMARY_KEY_RE.search(class_source)
    ts = _TIMESTAMPS_RE.search(class_source)
    fill = _FILLABLE_RE.search(class_source)
    fillable: list[str] = []
    if fill:
        fillable = re.findall(r"['\"]([A-Za-z0-9_]+)['\"]", fill.group(1))
    return {
        "primary_key": pk.group(1) if pk else "id",
        "timestamps": (ts.group(1) == "true") if ts else True,
        "fillable": fillable,
    }


def _snake_plural(name: str) -> str:
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
    if snake.endswith("y") and not snake.endswith(("ay", "ey", "oy", "uy")):
        return snake[:-1] + "ies"
    if snake.endswith(("s", "x", "z", "ch", "sh")):
        return snake + "es"
    return snake + "s"


class TableResolver:
    """
    Resolves table references inside method bodies.

    Holds the constant maps (DbTables and any per-class `const TABLE_*`) plus
    a model-name -> table map, so `DB::table(DbTables::TABLE_ORDERS)` and
    `Order::where(...)` both land on the same DbTable node.
    """

    def __init__(self) -> None:
        # "DbTables" -> {"TABLE_ORDERS": "orders"}
        self.const_maps: dict[str, dict[str, str]] = {}
        # "Order" -> "orders"
        self.model_tables: dict[str, str] = {}
        self._known: set[str] | None = None

    def add_constants(self, holder: str, consts: dict[str, str]) -> None:
        self.const_maps.setdefault(holder, {}).update(consts)
        self._known = None

    def add_model(self, model_short: str, table: str) -> None:
        if table:
            self.model_tables[model_short] = table
            self._known = None

    def _lookup_const(self, holder: str, const: str) -> str:
        # Try the named holder first, then any holder (self::TABLE_X inside a
        # repository usually refers to a constant it imported or redeclared).
        if holder in self.const_maps and const in self.const_maps[holder]:
            return self.const_maps[holder][const]
        for consts in self.const_maps.values():
            if const in consts:
                return consts[const]
        return ""

    @property
    def known_tables(self) -> set[str]:
        """Every table name we have seen declared anywhere -- the valid universe."""
        if self._known is None:
            self._known = set(self.model_tables.values())
            for consts in self.const_maps.values():
                self._known.update(consts.values())
        return self._known

    def find_table_access(
        self,
        method_source: str,
        property_types: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        All table touches in one method body.

        Returns [{table, via, is_write, confidence}, ...], de-duplicated on
        (table, is_write). Emitting one edge per call site would add ~10x the
        edges for no extra information -- the same repository method hits the
        same table dozens of times.
        """
        found: dict[tuple[str, bool], dict[str, Any]] = {}

        def record(table: str, via: str, is_write: bool, confidence: float) -> None:
            if not table:
                return
            key = (table, is_write)
            prev = found.get(key)
            if prev is None or confidence > prev["confidence"]:
                found[key] = {
                    "table": table,
                    "via": via,
                    "is_write": is_write,
                    "confidence": confidence,
                }

        # DB::table(...) -- decide read vs write from the chained terminator.
        for m in _DB_TABLE_RE.finditer(method_source):
            table = m.group("literal") or self._lookup_const(
                m.group("holder") or "", m.group("const") or ""
            )
            if not table:
                continue
            tail = method_source[m.end() : m.end() + 400]
            is_write = any(f"->{w}(" in tail for w in WRITE_METHODS)
            record(table, "DB::table", is_write, 1.0)

        # Raw SQL. The statement is usually assembled into a $query variable
        # well before the DB::select($query) call, so scan the whole method
        # body rather than a window after the call site.
        raw_ops = [m.group("op") for m in _DB_RAW_RE.finditer(method_source)]
        if raw_ops:
            is_write = any(op != "select" for op in raw_ops)
            via = f"DB::{raw_ops[0]}"
            # Only accept scraped names that are real tables somewhere in the
            # project. Without this filter, prose in comments ("...from web",
            # "...from which") is indistinguishable from a FROM clause.
            for t in set(_SQL_TABLE_RE.findall(method_source)):
                if t.lower() in self.known_tables:
                    record(t.lower(), via, is_write, 0.6)
            # Constants concatenated into the SQL string name real tables too.
            for m in _BARE_CONST_RE.finditer(method_source):
                record(
                    self._lookup_const(m.group("holder"), m.group("const")),
                    via, is_write, 0.8,
                )

        # Model::where(...) etc -- table comes from the model map.
        for m in _MODEL_STATIC_RE.finditer(method_source):
            table = self.model_tables.get(m.group("model"), "")
            if table:
                record(table, "Model::query", m.group("method") in WRITE_METHODS, 0.9)

        # $this->BankReceipt->where(...) -- the dominant repository idiom.
        # The property's concrete class comes from the constructor parameter,
        # so this needs the receiver map built by receivers.build_property_types.
        if property_types:
            from phpkg.indexer.laravel.receivers import find_property_query_calls

            for cls, method in find_property_query_calls(method_source, property_types):
                table = self.model_tables.get(cls, "")
                if table:
                    record(table, "$this->model", method in WRITE_METHODS, 0.85)

        return list(found.values())


def method_source(method_node: Node) -> str:
    """Raw text of a method body, for the regex-based resolvers above."""
    return get_node_text(method_node)


def class_body_source(class_node: Node) -> str:
    """
    Raw text of a class body *excluding* method bodies.

    Property declarations like `protected $table` live here; scanning the whole
    class would also pick up strings inside methods.
    """
    method_spans = [
        (n.start_byte, n.end_byte)
        for n in find_nodes_by_type(class_node, "method_declaration")
    ]
    text = get_node_text(class_node)
    if not method_spans:
        return text
    base = class_node.start_byte
    out = []
    cursor = 0
    for start, end in sorted(method_spans):
        out.append(text[cursor : start - base])
        cursor = end - base
    out.append(text[cursor:])
    return "".join(out)

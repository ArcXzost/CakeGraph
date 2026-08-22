"""
CakePHP 2 table access resolution -- Method-level READS_TABLE/WRITES_TABLE.

Laravel's extractor resolves table access per method
(phpkg.indexer.laravel.tables); CakePHP's never did, which silently broke
both cross-stack tools for the CakePHP side. Confirmed on the live graph:

    table_consumers("orders")                    -> 38 Laravel readers, 0 Cake
    cross_stack_blast_radius("UsersController")   -> "no table access found", LOW risk
                                                      (despite `users` being touched
                                                       hundreds of times)

The second one is the more serious failure: a Controller only ever gets a
FETCHES_TABLE edge to a Model (class-level), never its own table edge, and
nothing populated Method->DbTable for Cake at all -- so any Controller-origin
cross-stack query returned a false "no risk" negative.

This reuses the exact same alias/association-chain matching CALLS_METHOD
already does (phpkg.indexer.cake.receivers), so `$this->User->find()` and
`$this->User->Managerole->save()` resolve through $uses/loadModel/inflection
and associations exactly like a real call would. The one difference:
CALLS_METHOD only attributes a call when the target method is declared
somewhere we indexed, and CakePHP's ORM verbs (find/save/delete/...) are
framework internals never declared in application code -- so CALLS_METHOD
correctly never emits them, but that silence is exactly the call that means
"this method touches a table". This module classifies read vs write on the
verb itself instead of requiring a declared method.
"""

from __future__ import annotations

import re

from phpkg.indexer.cake.context import CakeContext

WRITE_METHODS = {
    "save", "saveAll", "saveMany", "saveAssociated", "saveField",
    "updateAll", "delete", "deleteAll", "create",
}
READ_METHODS = {"find", "findAll", "read", "query", "hasAny", "field"}

# Same shapes as phpkg.indexer.cake.receivers, kept in sync deliberately --
# a table touch and a method call are resolved through the identical
# alias/association chain, just classified differently at the end.
_CHAIN2_RE = re.compile(
    r"\$this->(?P<a1>[A-Z]\w*)->(?P<a2>[A-Z]\w*)->(?P<method>[a-zA-Z_]\w*)\s*\("
)
_CHAIN1_RE = re.compile(
    r"\$this->(?P<alias>[A-Z]\w*)->(?P<method>[a-zA-Z_]\w*)\s*\("
)
_SELF_RE = re.compile(r"\$this->(?P<method>[a-z_]\w*)\s*\(")


def _classify(method: str) -> str | None:
    if method in WRITE_METHODS:
        return "write"
    if method in READ_METHODS or method.startswith(("findBy", "findAllBy")):
        return "read"
    return None


def find_table_access(
    method_source: str,
    owner_class: str,
    ctx: CakeContext,
) -> list[dict[str, object]]:
    """
    Table touches in one method body, de-duplicated on (table, is_write).

    Returns [{"table": str, "is_write": bool, "confidence": float, "via": str}].
    Only classified CakePHP ORM verbs on a resolved Model produce an entry --
    unrelated `$this->someHelper()` calls are filtered by `_classify` returning
    None, so this cannot manufacture a table edge from an arbitrary call.
    """
    found: dict[tuple[str, bool], dict[str, object]] = {}

    def record(model: str, method: str, confidence: float, via: str) -> None:
        kind = _classify(method)
        if kind is None or not ctx.is_model(model):
            return
        table = ctx.model_tables.get(model)
        if not table:
            return
        key = (table, kind == "write")
        prev = found.get(key)
        if prev is None or confidence > float(prev["confidence"]):
            found[key] = {
                "table": table,
                "is_write": kind == "write",
                "confidence": confidence,
                "via": via,
            }

    consumed: list[tuple[int, int]] = []

    # $this->Alias->Assoc->method() -- most specific, match first.
    for m in _CHAIN2_RE.finditer(method_source):
        first = ctx.resolve_alias(owner_class, m.group("a1"))
        if not first:
            continue
        second = ctx.resolve_alias(first, m.group("a2"))
        if second:
            record(second, m.group("method"), 0.85, "assoc_chain")
            consumed.append((m.start(), m.end()))

    def overlaps(start: int, end: int) -> bool:
        return any(s <= start < e for s, e in consumed)

    # $this->Alias->method()
    for m in _CHAIN1_RE.finditer(method_source):
        if overlaps(m.start(), m.end()):
            continue
        target = ctx.resolve_alias(owner_class, m.group("alias"))
        if target:
            record(target, m.group("method"), 0.9, "alias")

    # A Model touching its own table: $this->find(...) / $this->save(...).
    if ctx.is_model(owner_class):
        for m in _SELF_RE.finditer(method_source):
            record(owner_class, m.group("method"), 0.95, "this")

    return list(found.values())

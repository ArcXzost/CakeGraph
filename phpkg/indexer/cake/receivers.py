"""
CakePHP 2 call-site resolution.

The four shapes that carry essentially all of the call graph in a CakePHP 2 app
(counted over app/Controller + app/Model):

    $this->method(                    21,064   own class, or an ancestor
    $this->Model->method(             15,841   alias -> Model/Component
    $this->Model->Assoc->method(      13,882   alias -> Model -> its association
    Class::method(                     9,552   static

`$this->User->Managerole->find()` is the interesting one: `User` comes from
$uses / loadModel() / controller-name inflection, `Managerole` from User's
$belongsTo, and only then is `find` attributable. That is why this needs the
project-level CakeContext rather than just the current file.

Edges are de-duplicated per (target_class, method) and validated against the
context's known (class, method) set, so an unresolvable receiver produces no
edge rather than a wrong one.
"""

from __future__ import annotations

import re

from phpkg.indexer.cake.context import CakeContext

# $this->Alias->Assoc->method(
_CHAIN2_RE = re.compile(
    r"\$this->(?P<a1>[A-Z]\w*)->(?P<a2>[A-Z]\w*)->(?P<method>[a-zA-Z_]\w*)\s*\("
)
# $this->Alias->method(
_CHAIN1_RE = re.compile(
    r"\$this->(?P<alias>[A-Z]\w*)->(?P<method>[a-zA-Z_]\w*)\s*\("
)
# $this->method(   (lowercase -> a method, not a magic model property)
_SELF_RE = re.compile(r"\$this->(?P<method>[a-z_]\w*)\s*\(")
# Class::method(
_STATIC_RE = re.compile(r"\b(?P<cls>[A-Z]\w*)::(?P<method>[a-z_]\w*)\s*\(")
# ClassRegistry::init('X')->method(
_REGISTRY_RE = re.compile(
    r"ClassRegistry::init\s*\(\s*['\"](?P<model>[A-Za-z_]\w*)['\"]\s*\)"
    r"\s*->\s*(?P<method>[a-zA-Z_]\w*)\s*\("
)

# CakePHP's model finder API and framework helpers: calls into the framework,
# not into indexed application code. Emitting these would bury real edges.
FRAMEWORK_METHODS = {
    "find", "save", "saveAll", "saveMany", "saveAssociated", "delete",
    "deleteAll", "updateAll", "field", "read", "set", "create", "query",
    "getDataSource", "begin", "commit", "rollback", "validates", "exists",
    "clear", "id", "getLastInsertID", "hasAny", "getAffectedRows",
    "bindModel", "unbindModel", "setSource", "escapeField", "cacheQueries",
    "redirect", "render", "referer", "log", "flash", "requestAction",
    "paginate", "loadModel", "beforeFilter", "afterFilter", "beforeRender",
}
# Measured over app/Controller + app/Model: static calls here are ~100%
# CakePHP framework utilities -- Set (3,742), Configure (1,511),
# ClassRegistry (1,324), CakeSession (1,250), App (1,082). There is almost no
# application-level static API on the CakePHP side, so filtering these leaves
# only genuine intra-app static calls.
_FRAMEWORK_CLASSES = {
    "ClassRegistry", "Configure", "CakeSession", "CakeLog", "CakeTime",
    "CakeNumber", "CakeEmail", "Cache", "Router", "Inflector", "Set", "Hash",
    "HASH", "App", "CakeText", "Validation", "Security", "Debugger", "File",
    "Folder", "Xml", "String", "CakeRequest", "CakeResponse",
    "ConnectionManager", "CakeEventManager", "CakePlugin", "CakeNumber",
    "Exception", "PHPExcel", "DateTime", "DateTimeZone", "PDO", "Closure",
    "ArrayObject", "Model", "Controller", "AppModel",
}


def resolve_calls(
    method_source: str,
    owner_class: str,
    ctx: CakeContext,
) -> list[dict[str, object]]:
    """
    Resolve every attributable call in one method body.

    Returns [{target_class, method, confidence, via}, ...] de-duplicated on
    (target_class, method). Only targets that exist in the context are emitted.
    """
    out: dict[tuple[str, str], dict[str, object]] = {}

    def record(cls: str, method: str, confidence: float, via: str) -> None:
        if not cls or not method or method in FRAMEWORK_METHODS:
            return
        # Attribute to the class that actually declares it (walks EXTENDS, so a
        # call to an AppModel helper lands on AppModel, not the subclass).
        owner = ctx.owner_of_method(cls, method)
        if not owner:
            return
        key = (owner, method)
        prev = out.get(key)
        if prev is None or confidence > float(prev["confidence"]):
            out[key] = {
                "target_class": owner,
                "method": method,
                "confidence": confidence,
                "via": via,
            }

    consumed: list[tuple[int, int]] = []

    # 1. $this->Alias->Assoc->method()  -- most specific, match first
    for m in _CHAIN2_RE.finditer(method_source):
        first = ctx.resolve_alias(owner_class, m.group("a1"))
        if not first:
            continue
        second = ctx.resolve_alias(first, m.group("a2"))
        if second:
            record(second, m.group("method"), 0.8, "assoc_chain")
            consumed.append((m.start(), m.end()))

    def overlaps(start: int, end: int) -> bool:
        return any(s <= start < e for s, e in consumed)

    # 2. $this->Alias->method()
    for m in _CHAIN1_RE.finditer(method_source):
        if overlaps(m.start(), m.end()):
            continue
        target = ctx.resolve_alias(owner_class, m.group("alias"))
        if target:
            record(target, m.group("method"), 0.9, "alias")

    # 3. $this->method()  -- own class or an ancestor
    for m in _SELF_RE.finditer(method_source):
        record(owner_class, m.group("method"), 0.95, "this")

    # 4. Class::method()
    for m in _STATIC_RE.finditer(method_source):
        cls = m.group("cls")
        if cls in _FRAMEWORK_CLASSES:
            continue
        record(cls, m.group("method"), 0.85, "static")

    # 5. ClassRegistry::init('X')->method()
    for m in _REGISTRY_RE.finditer(method_source):
        record(m.group("model"), m.group("method"), 0.9, "class_registry")

    return list(out.values())


def resolve_model_bindings(
    class_source: str,
    owner_class: str,
    ctx: CakeContext,
) -> list[dict[str, str]]:
    """
    Models a controller binds, for FETCHES_TABLE edges.

    Covers the two mechanisms the old extractor missed entirely -- $uses and
    loadModel() -- which together account for ~1,144 of the ~2,269 model-binding
    sites in this codebase. Only ClassRegistry::init() was handled before.
    """
    bindings = ctx.controller_models.get(owner_class, {})
    out: list[dict[str, str]] = []
    for alias, model in bindings.items():
        if ctx.is_model(model):
            out.append({"alias": alias, "model": model})
    return out

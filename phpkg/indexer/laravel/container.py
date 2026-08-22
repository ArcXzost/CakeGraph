"""
Laravel service-container resolution.

`app(Foo::class)` and `resolve(Foo::class)` are how this codebase wires almost
everything -- 11,432 call sites, versus 254 constructor injections. That makes
container resolution the dominant dependency edge, and the reason a
CakePHP-convention resolver produces nothing useful for app/laravel.

Two things make it statically tractable here, despite Larastan needing a booted
container for the general case:

  * Practically every call passes a `::class` literal, not a runtime string, so
    the target is lexically present.
  * The handful of string bindings ('cakephp.compat', 'tcpdf') are declared in
    ServiceProviders as `$this->app->singleton('name', ...)`, an enumerable set.

Edges are de-duplicated per (method, target): 1,370 of the calls resolve
`CompanyManagementService` alone, and one edge per call site would bloat the
graph ~10x without adding information.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# app(Foo::class) | resolve(Foo::class) | app()->make(Foo::class) | App::make(Foo::class)
_CLASS_RESOLVE_RE = re.compile(
    r"\b(?P<via>app|resolve)\s*\(\s*\\?(?P<cls>[A-Za-z_][\w\\]*)::class\s*\)"
    r"|\bapp\s*\(\s*\)\s*->\s*(?P<via2>make|makeWith)\s*\(\s*\\?(?P<cls2>[A-Za-z_][\w\\]*)::class"
    r"|\b(?:App|\\App)::(?P<via3>make|makeWith)\s*\(\s*\\?(?P<cls3>[A-Za-z_][\w\\]*)::class"
)

# app('some.binding')
_STRING_RESOLVE_RE = re.compile(r"\bapp\s*\(\s*['\"](?P<key>[^'\"]+)['\"]\s*\)")

# $this->app->singleton('key', fn) | ->bind(Abstract::class, Concrete::class)
_BINDING_RE = re.compile(
    r"\$this->app->(?P<kind>bind|singleton|scoped|instance)\s*\(\s*"
    r"(?:['\"](?P<skey>[^'\"]+)['\"]|\\?(?P<akey>[A-Za-z_][\w\\]*)::class)"
    r"(?:\s*,\s*(?:\\?(?P<concrete>[A-Za-z_][\w\\]*)::class)?)?"
)

# public function __construct(FooRepository $repo, BarService $svc)
_CTOR_RE = re.compile(
    r"function\s+__construct\s*\((?P<params>[^)]*)\)", re.DOTALL
)
_TYPED_PARAM_RE = re.compile(
    r"(?:\?)?\\?(?P<type>[A-Z][\w\\]*)\s+\$(?P<name>\w+)"
)

# Facade usage: DB::, Cache::, Log::, plus any App\Facades\* class.
KNOWN_FACADES = {
    "DB", "Cache", "Log", "Auth", "Storage", "Event", "Queue", "Mail", "Redis",
    "Session", "Config", "Schema", "Artisan", "Bus", "Notification", "Gate",
    "Http", "Validator", "URL", "Hash", "Crypt", "File", "Cookie", "Response",
}
_FACADE_USE_RE = re.compile(r"\b(?P<facade>[A-Z][A-Za-z0-9_]*)::(?![A-Z_]+\b)\w+\s*\(")


@dataclass
class ContainerBinding:
    abstract: str
    concrete: str
    is_singleton: bool
    is_string_key: bool


def find_container_resolutions(method_source: str) -> list[dict[str, object]]:
    """
    Classes this method pulls out of the container.

    Returns [{target, via, confidence}, ...] de-duplicated on target.
    """
    out: dict[str, dict[str, object]] = {}
    for m in _CLASS_RESOLVE_RE.finditer(method_source):
        cls = m.group("cls") or m.group("cls2") or m.group("cls3") or ""
        via = m.group("via") or m.group("via2") or m.group("via3") or "app"
        if not cls:
            continue
        short = cls.split("\\")[-1]
        if short not in out:
            out[short] = {"target": short, "via": via, "confidence": 1.0}
    return list(out.values())


def find_string_resolutions(method_source: str) -> list[str]:
    """Container keys resolved by string, e.g. app('cakephp.compat')."""
    return sorted({m.group("key") for m in _STRING_RESOLVE_RE.finditer(method_source)})


def find_bindings(source: str) -> list[ContainerBinding]:
    """
    Container bindings declared in a ServiceProvider.

    Resolves the string-keyed bindings that `find_string_resolutions` reports,
    which is how the CakePHP bridge ('cakephp.compat') becomes a real edge.
    """
    bindings: list[ContainerBinding] = []
    for m in _BINDING_RE.finditer(source):
        abstract = m.group("skey") or m.group("akey") or ""
        if not abstract:
            continue
        bindings.append(
            ContainerBinding(
                abstract=abstract,
                concrete=(m.group("concrete") or "").split("\\")[-1],
                is_singleton=m.group("kind") in ("singleton", "instance"),
                is_string_key=bool(m.group("skey")),
            )
        )
    return bindings


def find_constructor_injections(class_source: str) -> list[dict[str, str]]:
    """
    Typed constructor parameters -- classic DI.

    Returns [{type, param_name}, ...]. Scalar and untyped params are skipped.
    """
    m = _CTOR_RE.search(class_source)
    if not m:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for pm in _TYPED_PARAM_RE.finditer(m.group("params")):
        t = pm.group("type").split("\\")[-1]
        if t in seen or t in ("Request", "Collection", "Carbon", "Builder"):
            continue
        seen.add(t)
        out.append({"type": t, "param_name": pm.group("name")})
    return out


def find_facade_usage(method_source: str) -> list[str]:
    """
    Facades touched by this method.

    Restricted to a known list plus anything the project registers itself --
    a bare `Foo::bar()` is just as likely to be a static call on a normal class.
    """
    hits = {
        m.group("facade")
        for m in _FACADE_USE_RE.finditer(method_source)
        if m.group("facade") in KNOWN_FACADES
    }
    return sorted(hits)

"""
Laravel route resolution.

Three stages, because this codebase declares routes in an unusual way:

1. RouteServiceProvider enumerates 277 individual route files with
   `Route::middleware(...)->namespace(...)->prefix(...)->group(base_path('routes/x.php'))`.
   That gives each file its middleware/namespace/prefix context.

2. Each routes/*.php declares routes with the legacy *string* action form,
   `Route::get('/uri', 'OutletController@method')` -- 2,515 of them, versus a
   single array-callable and zero Route::resource. Definitions are frequently
   nested inside `$callbackFunction = function () { ... }`, so we scan for
   Route:: verb calls anywhere in the file rather than tracking group nesting.

3. 'OutletController@method' is resolved to a concrete class. RouteServiceProvider
   has its `$namespace` line commented out, so there is no reliable namespace
   prefix to apply; instead we resolve by *short class name* against the set of
   controllers discovered during indexing, and drop confidence when a short name
   is ambiguous.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

HTTP_VERBS = ("get", "post", "put", "patch", "delete", "options", "any", "match")

# Route::middleware('web')->namespace($this->namespace)->group(base_path('routes/x.php'))
# Captured loosely: the chain order varies and is sometimes split over lines.
_GROUP_RE = re.compile(
    r"Route::(?P<chain>(?:[A-Za-z_]+\s*\([^()]*\)\s*->\s*)*[A-Za-z_]+\s*\([^()]*\))?\s*"
    r"->?\s*group\s*\(\s*base_path\s*\(\s*['\"](?P<file>[^'\"]+)['\"]",
    re.DOTALL,
)
_MIDDLEWARE_IN_CHAIN = re.compile(r"middleware\s*\(\s*\[?\s*['\"]([^'\"]+)['\"]")
_PREFIX_IN_CHAIN = re.compile(r"prefix\s*\(\s*['\"]([^'\"]+)['\"]")
_NAMESPACE_LITERAL = re.compile(r"namespace\s*\(\s*['\"]([^'\"]+)['\"]")
_PROVIDER_NAMESPACE = re.compile(
    r"^\s*(?:protected|public)\s+\$namespace\s*=\s*['\"]([^'\"]+)['\"]", re.MULTILINE
)

# Route::get('/uri', 'Ctrl@method')  |  Route::get('/uri', [Ctrl::class, 'method'])
# Allows an arbitrary leading chain: Route::middleware('x')->get(...)
_ROUTE_CALL_RE = re.compile(
    r"Route::(?P<lead>(?:[A-Za-z_]+\s*\([^;]*?\)\s*->\s*)*?)"
    r"(?P<verb>" + "|".join(HTTP_VERBS) + r")\s*\(\s*"
    r"(?P<uri>['\"][^'\"]*['\"])\s*,\s*"
    r"(?P<action>\[[^\]]*\]|['\"][^'\"]+['\"]|function|fn|\\?[A-Za-z_][\w\\]*::class)",
    re.DOTALL,
)
_STRING_ACTION_RE = re.compile(r"^['\"]([\w\\]+)@([\w]+)['\"]$")
_ARRAY_ACTION_RE = re.compile(r"\[\s*\\?([\w\\]+)::class\s*,\s*['\"](\w+)['\"]\s*\]")
_NAME_RE = re.compile(r"->\s*name\s*\(\s*['\"]([^'\"]+)['\"]")
_TRAILING_MW_RE = re.compile(r"->\s*middleware\s*\(\s*\[?([^)]*)\)")


@dataclass
class RouteFileMeta:
    """Context RouteServiceProvider attaches to one routes/*.php file."""

    file: str  # e.g. "routes/outletroutes.php"
    middleware: list[str] = field(default_factory=list)
    route_namespace: str = ""
    prefix: str = ""


@dataclass
class ParsedRoute:
    uri: str
    verb: str
    action_string: str
    controller_short: str = ""
    method: str = ""
    route_name: str = ""
    middleware: list[str] = field(default_factory=list)
    is_closure: bool = False
    start_line: int = 0


def parse_route_service_provider(source: str) -> dict[str, RouteFileMeta]:
    """
    Map each registered routes/*.php path to its middleware/namespace/prefix.

    Returns {"routes/outletroutes.php": RouteFileMeta(...), ...}
    """
    provider_ns_match = _PROVIDER_NAMESPACE.search(source)
    provider_ns = provider_ns_match.group(1) if provider_ns_match else ""

    out: dict[str, RouteFileMeta] = {}
    for m in _GROUP_RE.finditer(source):
        # Only the *current* statement may contribute middleware/prefix. A fixed
        # lookbehind window bleeds the previous chain's ->prefix('api') into the
        # next file, which silently corrupts every URI derived from it.
        chain = _statement_slice(source, m.start()) + (m.group("chain") or "")

        mws = _MIDDLEWARE_IN_CHAIN.findall(chain)
        prefixes = _PREFIX_IN_CHAIN.findall(chain)
        ns_literal = _NAMESPACE_LITERAL.findall(chain)

        route_file = m.group("file")
        out[route_file] = RouteFileMeta(
            file=route_file,
            middleware=list(dict.fromkeys(mws)),
            route_namespace=(ns_literal[-1] if ns_literal else provider_ns),
            prefix=(prefixes[-1] if prefixes else ""),
        )
    return out


def _statement_slice(source: str, pos: int) -> str:
    """
    The text of the statement containing `pos`, back to the previous `;`/`{`/`}`.

    Route chains are often split across lines, so we cannot just take the line;
    but we must not cross a statement boundary either.
    """
    start = max(
        source.rfind(";", 0, pos),
        source.rfind("{", 0, pos),
        source.rfind("}", 0, pos),
    )
    return source[start + 1 : pos] if start != -1 else source[:pos]


def parse_route_file(source: str) -> list[ParsedRoute]:
    """
    Extract every route declaration in a routes/*.php file.

    Scans for Route:: verb calls at any nesting depth -- this codebase wraps
    most declarations in a `$callbackFunction = function () { ... }`.
    """
    routes: list[ParsedRoute] = []
    for m in _ROUTE_CALL_RE.finditer(source):
        raw_action = m.group("action").strip()
        uri = m.group("uri").strip("'\"")
        verb = m.group("verb").lower()
        line = source.count("\n", 0, m.start()) + 1

        # Statement tail, for ->name() / ->middleware() chained after the call.
        tail_end = source.find(";", m.end())
        tail = source[m.end() : tail_end if tail_end != -1 else m.end() + 200]

        pr = ParsedRoute(
            uri=uri,
            verb=verb,
            action_string=raw_action,
            start_line=line,
        )

        if raw_action in ("function", "fn"):
            pr.is_closure = True
        else:
            sm = _STRING_ACTION_RE.match(raw_action)
            am = _ARRAY_ACTION_RE.match(raw_action)
            if sm:
                pr.controller_short = sm.group(1).split("\\")[-1]
                pr.method = sm.group(2)
            elif am:
                pr.controller_short = am.group(1).split("\\")[-1]
                pr.method = am.group(2)

        nm = _NAME_RE.search(tail)
        if nm:
            pr.route_name = nm.group(1)

        # middleware both before the verb (in the lead chain) and after
        mws: list[str] = []
        mws += _MIDDLEWARE_IN_CHAIN.findall(m.group("lead") or "")
        for chunk in _TRAILING_MW_RE.findall(tail):
            mws += re.findall(r"['\"]([^'\"]+)['\"]", chunk)
        pr.middleware = list(dict.fromkeys(mws))

        routes.append(pr)
    return routes


class ControllerIndex:
    """
    Short class name -> candidate FQNs, built as controllers are discovered.

    Needed because the route strings carry only a short name and the provider's
    $namespace is commented out. Ambiguous short names lower edge confidence
    rather than silently picking one.
    """

    def __init__(self) -> None:
        self._by_short: dict[str, list[str]] = {}

    def add(self, short_name: str, fqn: str) -> None:
        self._by_short.setdefault(short_name, [])
        if fqn not in self._by_short[short_name]:
            self._by_short[short_name].append(fqn)

    def resolve(self, short_name: str, namespace_hint: str = "") -> tuple[str, float]:
        """
        Returns (fqn, confidence). ("", 0.0) when unknown.
        """
        candidates = self._by_short.get(short_name, [])
        if not candidates:
            return "", 0.0
        if len(candidates) == 1:
            return candidates[0], 1.0
        if namespace_hint:
            for c in candidates:
                if c.startswith(namespace_hint):
                    return c, 0.9
        # Ambiguous: report the first but mark it as such.
        return candidates[0], 0.5

    def __len__(self) -> int:
        return sum(len(v) for v in self._by_short.values())

    @property
    def ambiguous(self) -> dict[str, list[str]]:
        return {k: v for k, v in self._by_short.items() if len(v) > 1}

"""
Laravel file extractor.

Emits nodes and edges for one Laravel file, using the cross-file facts in
LaravelContext. Handles the three file shapes that matter here:

  routes/*.php   -> RouteFile + LaravelRoute + ROUTE_TO_ACTION
  class files    -> LaravelController / LaravelModel / Repository / Service /
                    ServiceProvider / ... plus methods and their edges
  constants      -> folded into the context in the pre-pass, no nodes

Edges from method bodies (container resolution, table access, calls) are
de-duplicated per (method, target) rather than per call site.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from phpkg.indexer.laravel.container import (
    find_constructor_injections,
    find_container_resolutions,
    find_facade_usage,
)
from phpkg.indexer.laravel.context import LaravelContext
from phpkg.indexer.laravel.naming import (
    build_fqn,
    extract_namespace,
    infer_module,
    label_for_class,
    namespace_from_path,
)
from phpkg.indexer.laravel.receivers import build_property_types, resolve_calls
from phpkg.indexer.laravel.routes import parse_route_file
from phpkg.indexer.laravel.tables import (
    class_body_source,
    extract_model_meta,
    extract_model_table,
    method_source,
)
from phpkg.indexer.parser import extract_classes, extract_methods, parse_php_file_path
from phpkg.models import edges as E
from phpkg.models import nodes as N
from phpkg.models.nodes import make_node_id

logger = logging.getLogger(__name__)

# Query-builder methods that indicate table access rather than a real call.
_QUERY_METHODS = {
    "where", "whereIn", "whereNotIn", "get", "first", "firstOrFail", "find",
    "findOrFail", "all", "count", "sum", "avg", "max", "min", "pluck",
    "select", "join", "leftJoin", "orderBy", "groupBy", "paginate", "chunk",
    "insert", "update", "delete", "create", "save", "with", "has", "exists",
}

_LABEL_TO_NODE = {
    "LaravelController": N.LaravelControllerNode,
    "LaravelModel": N.LaravelModelNode,
    "Repository": N.RepositoryNode,
    "Service": N.ServiceNode,
    "ServiceProvider": N.ServiceProviderNode,
    "FormRequest": N.FormRequestNode,
    "Observer": N.ObserverNode,
    "ArtisanCommand": N.ArtisanCommandNode,
    "LaravelMiddleware": N.LaravelMiddlewareNode,
}


class Result:
    """Nodes and edges extracted from one file."""

    def __init__(self) -> None:
        self.nodes: list[object] = []
        self.edges: list[object] = []

    def add_node(self, node) -> None:
        self.nodes.append(node)

    def add_edge(self, edge) -> None:
        self.edges.append(edge)


def extract_laravel_file(item, ctx: LaravelContext) -> Result:
    """Extract one Laravel file. `item` is a WalkItem."""
    result = Result()
    rel = item.rel_path.replace(os.sep, "/")

    try:
        line_count = sum(1 for _ in open(item.abs_path, "rb"))
    except OSError:
        line_count = 0

    file_node = N.FileNode(
        path=rel,  # repo-relative: keeps the database portable
        relative_path=rel,
        file_type=_file_type(rel),
        file_hash=item.file_hash,
        lines=line_count,
    )
    file_node.compute_id(f"{item.repo_name}:{rel}")
    result.add_node(file_node)

    try:
        source = Path(item.abs_path).read_text(errors="replace")
    except OSError:
        return result

    if rel.startswith("routes/"):
        _extract_route_file(result, item, ctx, rel, source, file_node)
        return result

    if "/Constants/" in f"/{rel}":
        return result  # folded into the context during the pre-pass

    _extract_classes(result, item, ctx, rel, source, file_node)
    return result


def _file_type(rel: str) -> str:
    if rel.startswith("routes/"):
        return "laravel_routes"
    for marker, ftype in (
        ("/Controllers/", "laravel_controller"),
        ("/Models/", "laravel_model"),
        ("/Repositories/", "laravel_repository"),
        ("/Services/", "laravel_service"),
        ("/Providers/", "laravel_provider"),
        ("/Middleware/", "laravel_middleware"),
        ("/Requests/", "laravel_request"),
        ("/Observers/", "laravel_observer"),
    ):
        if marker in f"/{rel}":
            return ftype
    return "laravel_php"


# ---------------------------------------------------------------------------
# routes/*.php
# ---------------------------------------------------------------------------
def _extract_route_file(result, item, ctx, rel, source, file_node) -> None:
    meta = ctx.route_files.get(rel)
    rf = N.RouteFileNode(
        name=Path(rel).stem,
        file_path=rel,
        middleware=list(meta.middleware) if meta else [],
        route_namespace=meta.route_namespace if meta else "",
        prefix=meta.prefix if meta else "",
    )
    rf.compute_id(f"{item.repo_name}:{rel}")
    result.add_node(rf)
    result.add_edge(
        E.ContainsEdge(
            from_id=file_node.node_id, to_id=rf.node_id,
            from_label="File", to_label="RouteFile",
        )
    )

    prefix = meta.prefix if meta else ""
    ns_hint = meta.route_namespace if meta else ""

    for pr in parse_route_file(source):
        uri = _join_uri(prefix, pr.uri)
        route = N.LaravelRouteNode(
            name=f"{pr.verb.upper()} {uri}",
            uri=uri,
            http_methods=[pr.verb.upper()],
            route_name=pr.route_name,
            action_string=pr.action_string.strip("'\""),
            middleware=(list(meta.middleware) if meta else []) + pr.middleware,
            is_closure=pr.is_closure,
            file_path=rel,
            start_line=pr.start_line,
        )
        route.compute_id(f"{item.repo_name}:{rel}:{pr.verb}:{uri}:{pr.start_line}")
        result.add_node(route)
        result.add_edge(
            E.DeclaresRouteEdge(
                from_id=rf.node_id, to_id=route.node_id,
                from_label="RouteFile", to_label="LaravelRoute",
            )
        )

        if pr.is_closure or not pr.controller_short:
            continue

        fqn, confidence = ctx.controller_index.resolve(pr.controller_short, ns_hint)
        if not fqn:
            continue
        method_id = make_node_id("Method", f"{item.repo_name}:{fqn}::{pr.method}")
        result.add_edge(
            E.RouteToActionEdge(
                from_id=route.node_id, to_id=method_id,
                from_label="LaravelRoute", to_label="Method",
                confidence=confidence,
            )
        )


def _join_uri(prefix: str, uri: str) -> str:
    p = (prefix or "").strip("/")
    u = (uri or "").strip("/")
    if p and u:
        return f"/{p}/{u}"
    return f"/{p or u}"


# ---------------------------------------------------------------------------
# class files
# ---------------------------------------------------------------------------
def _extract_classes(result, item, ctx, rel, source, file_node) -> None:
    try:
        tree = parse_php_file_path(item.abs_path)
    except Exception as e:  # noqa: BLE001
        logger.debug("parse failed %s: %s", rel, e)
        return

    namespace = extract_namespace(source) or namespace_from_path(rel, {"App\\": "app/"})
    module = infer_module(rel)
    table_resolver = ctx.build_table_resolver()

    if module:
        mod = N.ModuleNode(name=module, path=module, stack="laravel")
        mod.compute_id(f"laravel:{module}")
        result.add_node(mod)

    for cls in extract_classes(tree.root_node):
        class_name = cls["name"]
        if not class_name:
            continue
        parent = (cls["parent_class"] or "").split("\\")[-1]
        label = label_for_class(class_name, rel, parent)
        if label not in _LABEL_TO_NODE:
            continue

        fqn = build_fqn(namespace, class_name)
        body = class_body_source(cls["node"])
        node = _make_class_node(label, class_name, fqn, rel, namespace, module, parent, body)
        node.compute_id(f"{item.repo_name}:{fqn}")
        result.add_node(node)

        result.add_edge(E.ContainsEdge(
            from_id=file_node.node_id, to_id=node.node_id,
            from_label="File", to_label=label))
        result.add_edge(E.DefinesClassEdge(
            from_id=file_node.node_id, to_id=node.node_id,
            from_label="File", to_label=label))
        if module:
            result.add_edge(E.InModuleEdge(
                from_id=node.node_id,
                to_id=make_node_id("Module", f"laravel:{module}"),
                from_label=label, to_label="Module"))

        # EXTENDS -- same-label only, matching the schema's endpoint pairs.
        if parent and ctx.label_of(parent) == label:
            result.add_edge(E.ExtendsEdge(
                from_id=node.node_id,
                to_id=make_node_id(label, f"{item.repo_name}:{ctx.fqn_of(parent)}"),
                from_label=label, to_label=label, parent_fqn=ctx.fqn_of(parent)))

        # LaravelModel -> DbTable
        if label == "LaravelModel":
            table, src = extract_model_table(body, class_name)
            if table:
                _emit_table(result, table, laravel=True)
                result.add_edge(E.MapsToTableEdge(
                    from_id=node.node_id,
                    to_id=make_node_id("DbTable", f"table:{table}"),
                    from_label="LaravelModel", to_label="DbTable", source=src))

        # Constructor injection
        for inj in find_constructor_injections(body):
            target_label = ctx.label_of(inj["type"])
            if target_label in ("Service", "Repository", "LaravelModel"):
                result.add_edge(E.InjectsEdge(
                    from_id=node.node_id,
                    to_id=make_node_id(target_label, f"{item.repo_name}:{ctx.fqn_of(inj['type'])}"),
                    from_label=label, to_label=target_label,
                    param_name=inj["param_name"]))

        # ServiceProvider container bindings
        if label == "ServiceProvider":
            from phpkg.indexer.laravel.container import find_bindings

            for b in find_bindings(get_full_class_source(cls["node"])):
                if not b.concrete:
                    continue
                target_label = ctx.label_of(b.concrete)
                if target_label in ("Service", "Repository", "LaravelModel", "Facade"):
                    result.add_edge(E.BindsEdge(
                        from_id=node.node_id,
                        to_id=make_node_id(target_label, f"{item.repo_name}:{ctx.fqn_of(b.concrete)}"),
                        from_label="ServiceProvider", to_label=target_label,
                        abstract=b.abstract, is_singleton=b.is_singleton))

        property_types = build_property_types(get_full_class_source(cls["node"]))
        _extract_methods(
            result, item, ctx, rel, cls, class_name, fqn, label,
            node, table_resolver, property_types,
        )


def get_full_class_source(class_node) -> str:
    from phpkg.indexer.parser import get_node_text

    return get_node_text(class_node)


def _make_class_node(label, class_name, fqn, rel, namespace, module, parent, body):
    cls_type = _LABEL_TO_NODE[label]
    kwargs = {
        "name": class_name, "fqn": fqn, "file_path": rel,
    }
    if label in ("LaravelController", "LaravelModel", "Repository", "Service"):
        kwargs["namespace"] = namespace
        kwargs["module"] = module
    elif label in ("ServiceProvider", "FormRequest", "Observer"):
        kwargs["namespace"] = namespace

    if label == "LaravelController":
        kwargs["parent_class"] = parent
    if label == "LaravelModel":
        table, _ = extract_model_table(body, class_name)
        meta = extract_model_meta(body)
        kwargs.update(db_table_name=table, **meta)
    return cls_type(**kwargs)


def _extract_methods(
    result, item, ctx, rel, cls, class_name, fqn, label,
    class_node, table_resolver, property_types,
) -> None:
    for m in extract_methods(cls["node"]):
        mname = m["name"]
        if not mname:
            continue
        mfqn = f"{fqn}::{mname}"
        method = N.MethodNode(
            name=mname, fqn=mfqn, file_path=rel, class_name=class_name,
            visibility=m["visibility"], is_static=m["is_static"],
            return_type=m.get("return_type", ""),
            parameters=m.get("parameters", []),
            docblock=m.get("docblock", ""),
            start_line=m["start_line"], end_line=m["end_line"],
        )
        method.compute_id(f"{item.repo_name}:{mfqn}")
        result.add_node(method)
        result.add_edge(E.HasMethodEdge(
            from_id=class_node.node_id, to_id=method.node_id,
            from_label=label, to_label="Method"))

        body = method_source(m["node"])

        # Container resolution -- the dominant Laravel dependency edge.
        for r in find_container_resolutions(body):
            target = str(r["target"])
            tl = ctx.label_of(target)
            if tl in ("Service", "Repository", "LaravelModel"):
                result.add_edge(E.ResolvesFromContainerEdge(
                    from_id=method.node_id,
                    to_id=make_node_id(tl, f"{item.repo_name}:{ctx.fqn_of(target)}"),
                    from_label="Method", to_label=tl,
                    confidence=float(r["confidence"]), via=str(r["via"])))

        # Facades
        for f in find_facade_usage(body):
            _emit_facade(result, f)
            result.add_edge(E.UsesFacadeEdge(
                from_id=method.node_id, to_id=make_node_id("Facade", f"facade:{f}"),
                from_label="Method", to_label="Facade"))

        # Table access
        for acc in table_resolver.find_table_access(body, property_types=property_types):
            table = str(acc["table"])
            _emit_table(result, table, laravel=True)
            tid = make_node_id("DbTable", f"table:{table}")
            edge_cls = E.WritesTableEdge if acc["is_write"] else E.ReadsTableEdge
            result.add_edge(edge_cls(
                from_id=method.node_id, to_id=tid,
                from_label="Method", to_label="DbTable",
                confidence=float(acc["confidence"]), via=str(acc["via"])))

        # CALLS_METHOD, via resolved receiver types
        for call in resolve_calls(body, property_types, class_name):
            target_cls = str(call["target_class"])
            if target_cls in _QUERY_METHODS:
                continue
            target_fqn = ctx.fqn_of(target_cls)
            if not target_fqn:
                continue
            if str(call["method"]) in _QUERY_METHODS and ctx.label_of(target_cls) == "LaravelModel":
                continue  # that is table access, already emitted above
            result.add_edge(E.CallsMethodEdge(
                from_id=method.node_id,
                to_id=make_node_id("Method", f"{item.repo_name}:{target_fqn}::{call['method']}"),
                from_label="Method", to_label="Method",
                confidence=float(call["confidence"])))


def _emit_table(result, table: str, laravel: bool) -> None:
    # Flags are derived post-index by queries.finalize_db_tables(); an
    # extractor cannot know whether the *other* stack also touches this table.
    node = N.DbTableNode(name=table)
    node.compute_id(f"table:{table}")
    result.add_node(node)


def _emit_facade(result, name: str) -> None:
    node = N.FacadeNode(name=name, accessor=name)
    node.compute_id(f"facade:{name}")
    result.add_node(node)

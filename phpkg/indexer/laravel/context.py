"""
Project-level Laravel facts, gathered in a fast pre-pass.

Several Laravel edges cannot be resolved from a single file:

  * `Route::get('/x', 'OutletController@view')` needs to know which class
    `OutletController` is -- and RouteServiceProvider's $namespace is commented
    out, so the only reliable key is the short class name.
  * `DB::table(DbTables::TABLE_ORDERS)` needs the constants class.
  * `$this->BankReceipt->where(...)` needs BankReceipt's $table.
  * `app(CommonServices::class)` needs to know what kind of node that is.

So indexing Laravel is two-phase: a cheap regex pre-pass that builds this
context, then the real AST extraction per file. The pre-pass reads each file
once and does no parsing.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field

from phpkg.indexer.laravel.container import ContainerBinding, find_bindings
from phpkg.indexer.laravel.naming import (
    build_fqn,
    extract_namespace,
    infer_module,
    label_for_class,
    namespace_from_path,
)
from phpkg.indexer.laravel.routes import (
    ControllerIndex,
    RouteFileMeta,
    parse_route_service_provider,
)
from phpkg.indexer.laravel.tables import (
    extract_model_table,
    parse_constants_class,
)

logger = logging.getLogger(__name__)

_CLASS_DECL_RE = re.compile(
    r"^\s*(?:final\s+|abstract\s+)?class\s+(?P<name>[A-Za-z_]\w*)"
    r"(?:\s+extends\s+\\?(?P<parent>[\w\\]+))?",
    re.MULTILINE,
)


@dataclass
class ClassRef:
    """A Laravel class discovered in the pre-pass."""

    short_name: str
    fqn: str
    label: str
    rel_path: str
    module: str = ""
    parent_class: str = ""


@dataclass
class LaravelContext:
    """Cross-file facts for one Laravel repo."""

    repo_name: str
    repo_root: str
    # short class name -> ClassRef. Short names are unique here (272 of 273
    # controllers), which is what makes route-string resolution reliable.
    classes: dict[str, ClassRef] = field(default_factory=dict)
    controller_index: ControllerIndex = field(default_factory=ControllerIndex)
    # "routes/outletroutes.php" -> middleware / namespace / prefix
    route_files: dict[str, RouteFileMeta] = field(default_factory=dict)
    bindings: list[ContainerBinding] = field(default_factory=list)
    # constants holder -> {CONST: value}
    constants: dict[str, dict[str, str]] = field(default_factory=dict)
    # model short name -> physical table
    model_tables: dict[str, str] = field(default_factory=dict)
    modules: set[str] = field(default_factory=set)
    duplicate_short_names: dict[str, list[str]] = field(default_factory=dict)

    def label_of(self, short_name: str) -> str:
        ref = self.classes.get(short_name)
        return ref.label if ref else ""

    def fqn_of(self, short_name: str) -> str:
        ref = self.classes.get(short_name)
        return ref.fqn if ref else ""

    def build_table_resolver(self):
        from phpkg.indexer.laravel.tables import TableResolver

        tr = TableResolver()
        for holder, consts in self.constants.items():
            tr.add_constants(holder, consts)
        for model, table in self.model_tables.items():
            tr.add_model(model, table)
        return tr

    @property
    def summary(self) -> dict[str, int]:
        from collections import Counter

        labels = Counter(c.label for c in self.classes.values())
        return {
            "classes": len(self.classes),
            "route_files_registered": len(self.route_files),
            "bindings": len(self.bindings),
            "constant_holders": len(self.constants),
            "model_tables": len(self.model_tables),
            "modules": len(self.modules),
            "ambiguous_short_names": len(self.duplicate_short_names),
            **{f"label:{k}": v for k, v in labels.most_common()},
        }


def build_context(repo_name: str, repo_root: str, items) -> LaravelContext:
    """
    Pre-pass over every Laravel file in one repo.

    `items` is an iterable of WalkItem. Reads each file once; no AST parsing.
    """
    ctx = LaravelContext(repo_name=repo_name, repo_root=repo_root)
    psr4 = {"App\\": "app/"}

    for item in items:
        rel = item.rel_path.replace(os.sep, "/")
        try:
            source = open(item.abs_path, errors="replace").read()
        except OSError as e:
            logger.debug("pre-pass skipped %s: %s", rel, e)
            continue

        # RouteServiceProvider: the route-file -> middleware/namespace map.
        if rel.endswith("Providers/RouteServiceProvider.php"):
            ctx.route_files.update(parse_route_service_provider(source))

        # Any ServiceProvider may declare container bindings, including the
        # string-keyed 'cakephp.compat' bridge into the CakePHP app.
        if "ServiceProvider.php" in rel:
            ctx.bindings.extend(find_bindings(source))

        # Constants classes (app/Constants/DbTables.php and friends).
        if "/Constants/" in f"/{rel}":
            consts = parse_constants_class(source)
            if consts:
                holder = os.path.basename(rel)[:-4]
                ctx.constants.setdefault(holder, {}).update(consts)

        declared_ns = extract_namespace(source) or namespace_from_path(rel, psr4)
        module = infer_module(rel)
        if module:
            ctx.modules.add(module)

        for m in _CLASS_DECL_RE.finditer(source):
            name = m.group("name")
            parent = (m.group("parent") or "").split("\\")[-1]
            label = label_for_class(name, rel, parent)
            if not label:
                continue
            fqn = build_fqn(declared_ns, name)

            if name in ctx.classes and ctx.classes[name].fqn != fqn:
                ctx.duplicate_short_names.setdefault(name, [ctx.classes[name].fqn])
                ctx.duplicate_short_names[name].append(fqn)

            ctx.classes[name] = ClassRef(
                short_name=name, fqn=fqn, label=label, rel_path=rel,
                module=module, parent_class=parent,
            )

            if label == "LaravelController":
                ctx.controller_index.add(name, fqn)
            elif label == "LaravelModel":
                table, _src = extract_model_table(source, name)
                if table:
                    ctx.model_tables[name] = table

    return ctx

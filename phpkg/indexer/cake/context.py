"""
Project-level CakePHP 2 facts, gathered in a fast pre-pass.

Resolving `$this->User->Managerole->find()` needs three things no single file
knows:

  * that `User` is a Model class (not a Component),
  * that `Managerole` is one of `User`'s associations,
  * that `Managerole::find` exists (or is inherited from AppModel).

So, like the Laravel indexer, CakePHP indexing is two-phase: a cheap regex
pre-pass builds this context, then per-file extraction resolves calls against
it. Validating targets against a known (class, method) set is what keeps the
call graph precise instead of a pile of guesses.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

_CLASS_RE = re.compile(
    r"^\s*(?:final\s+|abstract\s+)?class\s+(?P<name>[A-Za-z_]\w*)"
    r"(?:\s+extends\s+(?P<parent>[\w\\]+))?",
    re.MULTILINE,
)
_METHOD_RE = re.compile(r"function\s+(?P<name>[A-Za-z_]\w*)\s*\(")

# public $uses = array('User', 'Order');
_USES_RE = re.compile(r"\$uses\s*=\s*(?:array\s*\(|\[)(?P<body>[^)\]]*)", re.DOTALL)
# $this->loadModel('Editlog')  /  loadModel( 'Editlog' )
_LOADMODEL_RE = re.compile(r"loadModel\s*\(\s*['\"](?P<model>[A-Za-z_]\w*)['\"]")
# public $components = array('Auth', 'Session' => array(...));
_COMPONENTS_RE = re.compile(
    r"\$components\s*=\s*(?:array\s*\(|\[)(?P<body>.*?)(?:\)\s*;|\]\s*;)", re.DOTALL
)
# public $belongsTo = array('Margin' => array(...), 'User');
_ASSOC_RE = re.compile(
    r"\$(?P<kind>belongsTo|hasMany|hasOne|hasAndBelongsToMany)\s*=\s*"
    r"(?:array\s*\(|\[)(?P<body>.*?)(?:\)\s*;|\]\s*;)",
    re.DOTALL,
)
# Association aliases appear as bare strings or as array keys.
_ALIAS_RE = re.compile(r"['\"]([A-Za-z_]\w*)['\"]")
_CLASSNAME_OVERRIDE_RE = re.compile(
    r"['\"](?P<alias>[A-Za-z_]\w*)['\"]\s*=>\s*array\s*\([^)]*?"
    r"['\"]className['\"]\s*=>\s*['\"](?P<cls>[A-Za-z_]\w*)['\"]",
    re.DOTALL,
)
# public $useTable = 'orders';  -- overrides the inflected default table name.
_USETABLE_RE = re.compile(r"\$useTable\s*=\s*['\"]([A-Za-z0-9_]+)['\"]")

CAKE_LABELS = {
    "Controller": "Controller",
    "Model": "Model",
    "Component": "Component",
    "Helper": "Helper",
    "Behavior": "Behavior",
    "Shell": "Shell",
    "Task": "Task",
}


def _label_for(class_name: str, rel_path: str) -> str:
    """CakePHP 2 has no namespaces, so the suffix and directory carry the type."""
    p = f"/{rel_path}"
    if class_name.endswith("Controller"):
        return "Controller"
    if class_name.endswith("Component"):
        return "Component"
    if class_name.endswith("Helper"):
        return "Helper"
    if class_name.endswith("Behavior"):
        return "Behavior"
    if class_name.endswith("Shell"):
        return "Shell"
    if class_name.endswith("Task"):
        return "Task"
    if "/Model/" in p:
        return "Model"
    return ""


@dataclass
class CakeContext:
    """Cross-file facts for one CakePHP 2 repo."""

    repo_name: str
    # short class name -> label
    classes: dict[str, str] = field(default_factory=dict)
    parents: dict[str, str] = field(default_factory=dict)
    # (class, method) pairs, for validating call targets
    methods: set[tuple[str, str]] = field(default_factory=set)
    # controller -> {alias: model class}
    controller_models: dict[str, dict[str, str]] = field(default_factory=dict)
    # controller -> {alias: component class}
    controller_components: dict[str, dict[str, str]] = field(default_factory=dict)
    # model -> {alias: target model class}
    model_associations: dict[str, dict[str, str]] = field(default_factory=dict)
    # model short name -> physical table
    model_tables: dict[str, str] = field(default_factory=dict)

    # -- lookups -----------------------------------------------------------
    def label_of(self, class_name: str) -> str:
        return self.classes.get(class_name, "")

    def is_model(self, class_name: str) -> bool:
        return self.classes.get(class_name) == "Model"

    def has_method(self, class_name: str, method: str) -> bool:
        """Direct hit, or inherited along the EXTENDS chain (AppModel etc.)."""
        seen: set[str] = set()
        current = class_name
        while current and current not in seen:
            seen.add(current)
            if (current, method) in self.methods:
                return True
            current = self.parents.get(current, "")
        return False

    def owner_of_method(self, class_name: str, method: str) -> str:
        """Which class in the inheritance chain actually declares `method`."""
        seen: set[str] = set()
        current = class_name
        while current and current not in seen:
            seen.add(current)
            if (current, method) in self.methods:
                return current
            current = self.parents.get(current, "")
        return ""

    def resolve_alias(self, owner: str, alias: str) -> str:
        """
        What class does `$this-><alias>` refer to inside `owner`?

        Order matters: an explicit component/association binding beats the
        fallback of "a Model with that name exists".
        """
        label = self.label_of(owner)
        if label == "Controller":
            comp = self.controller_components.get(owner, {}).get(alias)
            if comp:
                return comp
            model = self.controller_models.get(owner, {}).get(alias)
            if model:
                return model
        elif label == "Model":
            assoc = self.model_associations.get(owner, {}).get(alias)
            if assoc:
                return assoc

        # Inherited bindings (e.g. AppController's $components).
        parent = self.parents.get(owner, "")
        if parent and parent != owner:
            inherited = self.resolve_alias(parent, alias)
            if inherited:
                return inherited

        # Convention fallback: a Model or Component of that exact name.
        if self.is_model(alias):
            return alias
        if self.label_of(f"{alias}Component") == "Component":
            return f"{alias}Component"
        return ""

    @property
    def summary(self) -> dict[str, int]:
        from collections import Counter

        labels = Counter(self.classes.values())
        return {
            "classes": len(self.classes),
            "methods": len(self.methods),
            "controllers_with_model_bindings": len(self.controller_models),
            "controllers_with_components": len(self.controller_components),
            "models_with_associations": len(self.model_associations),
            "model_tables": len(self.model_tables),
            **{f"label:{k}": v for k, v in labels.most_common()},
        }


# Option keys inside an association/component config -- never aliases.
_CONFIG_KEYS = {
    "className", "foreignKey", "conditions", "dependent", "order", "fields",
    "limit", "joinTable", "associationForeignKey", "unique", "counterCache",
    "through", "type", "offset", "exclusive", "finderQuery", "counterScope",
    "propertyName", "strategy", "bindingKey", "cascadeCallbacks", "sort",
    "authenticate", "authorize", "loginAction", "loginRedirect",
    "logoutRedirect", "authError", "userModel", "scope", "recursive",
}

# 'Alias' => array( ... )  -- the whole keyed entry, so it can be excised.
_KEYED_ENTRY_RE = re.compile(
    r"['\"](?P<alias>[A-Za-z_]\w*)['\"]\s*=>\s*(?:array\s*\(|\[)", re.DOTALL
)


def _parse_aliases(body: str) -> dict[str, str]:
    """
    Aliases from a CakePHP 2 array property.

    Handles bare entries ('User') and keyed entries with a className override
    ('Owner' => array('className' => 'User')). Nested config arrays are excised
    before scanning for bare aliases, otherwise option *values* ('x' in
    'foreignKey' => 'x') get mistaken for aliases.
    """
    out: dict[str, str] = {}
    remaining = []
    cursor = 0

    for m in _KEYED_ENTRY_RE.finditer(body):
        if m.start() < cursor:
            continue
        alias = m.group("alias")
        nested = _balanced_end(body, m.end() - 1)
        inner = body[m.end():nested]
        override = re.search(
            r"['\"]className['\"]\s*=>\s*['\"]([A-Za-z_]\w*)['\"]", inner
        )
        out[alias] = override.group(1) if override else alias
        remaining.append(body[cursor:m.start()])
        cursor = min(nested + 1, len(body))

    remaining.append(body[cursor:])
    for alias in _ALIAS_RE.findall("".join(remaining)):
        if alias not in _CONFIG_KEYS:
            out.setdefault(alias, alias)
    return {k: v for k, v in out.items() if k not in _CONFIG_KEYS}


def _balanced_end(text: str, open_pos: int) -> int:
    """Index of the bracket closing the one at `open_pos`."""
    opener = text[open_pos]
    closer = ")" if opener == "(" else "]"
    depth = 0
    for i in range(open_pos, len(text)):
        if text[i] in "([":
            depth += 1
        elif text[i] in ")]":
            depth -= 1
            if depth == 0:
                return i
    return len(text)


def build_context(repo_name: str, items) -> CakeContext:
    """
    Pre-pass over every CakePHP file in one repo. Reads each file once.

    `items` is an iterable of WalkItem.
    """
    ctx = CakeContext(repo_name=repo_name)

    for item in items:
        rel = item.rel_path.replace(os.sep, "/")
        if not rel.endswith(".php"):
            continue  # .ctp templates declare no classes
        try:
            source = open(item.abs_path, errors="replace").read()
        except OSError as e:
            logger.debug("cake pre-pass skipped %s: %s", rel, e)
            continue

        class_spans: list[tuple[str, int, int]] = []
        matches = list(_CLASS_RE.finditer(source))
        for i, m in enumerate(matches):
            name = m.group("name")
            label = _label_for(name, rel)
            if not label:
                continue
            end = matches[i + 1].start() if i + 1 < len(matches) else len(source)
            class_spans.append((name, m.start(), end))
            ctx.classes[name] = label
            parent = (m.group("parent") or "").split("\\")[-1]
            if parent:
                ctx.parents[name] = parent

        for name, start, end in class_spans:
            body = source[start:end]
            for mm in _METHOD_RE.finditer(body):
                ctx.methods.add((name, mm.group("name")))

            label = ctx.classes.get(name, "")
            if label == "Controller":
                bindings: dict[str, str] = {}
                # CakePHP 2 auto-binds the model inflected from the controller
                # name: UsersController -> $this->User.
                default_model = _default_model_for(name)
                if default_model:
                    bindings[default_model] = default_model
                for um in _USES_RE.finditer(body):
                    bindings.update(_parse_aliases(um.group("body")))
                for lm in _LOADMODEL_RE.finditer(body):
                    model = lm.group("model")
                    bindings[model] = model
                if bindings:
                    ctx.controller_models[name] = bindings

                comps: dict[str, str] = {}
                for cm in _COMPONENTS_RE.finditer(body):
                    for alias in _parse_aliases(cm.group("body")):
                        comps[alias] = f"{alias}Component"
                if comps:
                    ctx.controller_components[name] = comps

            elif label == "Model":
                assocs: dict[str, str] = {}
                for am in _ASSOC_RE.finditer(body):
                    assocs.update(_parse_aliases(am.group("body")))
                if assocs:
                    ctx.model_associations[name] = assocs

                use_table = _USETABLE_RE.search(body)
                if use_table:
                    ctx.model_tables[name] = use_table.group(1)
                else:
                    ctx.model_tables[name] = _inflected_table_name(name)

    return ctx


def _inflected_table_name(class_name: str) -> str:
    """Same fallback the extractor uses when a Model has no $useTable."""
    try:
        from phpkg.indexer.resolver.inflector import Inflector

        return Inflector().db_table_name(class_name)
    except Exception:  # noqa: BLE001
        return ""


def _default_model_for(controller_name: str) -> str:
    """
    UsersController -> User. CakePHP 2 binds this automatically as $this->User.

    Uses the project's Inflector so irregular plurals match the model files.
    """
    if not controller_name.endswith("Controller"):
        return ""
    plural = controller_name[: -len("Controller")]
    if not plural:
        return ""
    try:
        from phpkg.indexer.resolver.inflector import Inflector

        return Inflector().singularize(plural)
    except Exception:  # noqa: BLE001
        return plural[:-1] if plural.endswith("s") else plural

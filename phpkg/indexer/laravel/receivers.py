"""
Receiver type resolution -- "what class is `$this->Foo`?"

This is the keystone resolver for app/laravel. The 705 repositories share one
idiom:

    public BaseModel $BankReceipt;

    public function __construct(BankReceipt $BankReceipt)
    {
        $this->BankReceipt = $BankReceipt;
    }

    ... later ...
    $this->BankReceipt->where(...)->get();

Note the declared property type is the *base* class (`BaseModel`); only the
constructor parameter carries the concrete type. Without resolving that, 611 of
705 repositories look like they touch no tables at all -- they appear to do
nothing.

The same map answers "what does `$this->X->y()` call?", so this feeds both
READS_TABLE/WRITES_TABLE and CALLS_METHOD.
"""

from __future__ import annotations

import re

# Declared types too generic to be useful as a receiver type. The concrete type
# comes from the constructor parameter instead.
GENERIC_TYPES = {
    "BaseModel", "Model", "BaseRepository", "Repository", "Builder",
    "Collection", "mixed", "object", "array", "string", "int", "bool", "float",
    "self", "static", "Request", "Carbon", "DataTables",
}

# public BaseModel $BankReceipt;   |   protected OutletRepository $outletRepo;
_TYPED_PROP_RE = re.compile(
    r"(?:public|protected|private)\s+(?:readonly\s+)?\??\\?"
    r"(?P<type>[A-Z][\w\\]*)\s+\$(?P<prop>\w+)\s*[;=]"
)

# function __construct(BankReceipt $BankReceipt, OutletRepository $repo)
_CTOR_RE = re.compile(r"function\s+__construct\s*\((?P<params>[^)]*)\)", re.DOTALL)
_TYPED_PARAM_RE = re.compile(r"(?:\?)?\\?(?P<type>[A-Z][\w\\]*)\s+\$(?P<name>\w+)")

# Constructor-promoted properties (PHP 8): __construct(private Foo $foo)
_PROMOTED_RE = re.compile(
    r"(?:public|protected|private)\s+(?:readonly\s+)?\??\\?"
    r"(?P<type>[A-Z][\w\\]*)\s+\$(?P<prop>\w+)"
)

# $this->BankReceipt = $BankReceipt;
_ASSIGN_RE = re.compile(r"\$this->(?P<prop>\w+)\s*=\s*\$(?P<param>\w+)\s*;")

# $this->Foo->bar(   -- the call we want to attribute
_PROP_CALL_RE = re.compile(r"\$this->(?P<prop>\w+)->(?P<method>\w+)\s*\(")

# $this->bar(  -- a call on the class itself
_SELF_CALL_RE = re.compile(r"\$this->(?P<method>\w+)\s*\(")

# static Foo::bar(
_STATIC_CALL_RE = re.compile(r"\b(?P<cls>[A-Z][\w]*)::(?P<method>[a-z]\w*)\s*\(")

# $var = app(Foo::class);  -- binds a local variable to a class
_LOCAL_CONTAINER_RE = re.compile(
    r"\$(?P<var>\w+)\s*=\s*(?:app|resolve)\s*\(\s*\\?(?P<cls>[A-Za-z_][\w\\]*)::class\s*\)"
)
# $var = new Foo(
_LOCAL_NEW_RE = re.compile(r"\$(?P<var>\w+)\s*=\s*new\s+\\?(?P<cls>[A-Z][\w\\]*)\s*\(")
# $var->method(
_VAR_CALL_RE = re.compile(r"\$(?P<var>\w+)->(?P<method>\w+)\s*\(")


def _short(t: str) -> str:
    return t.split("\\")[-1]


def build_property_types(class_source: str) -> dict[str, str]:
    """
    Map property name -> concrete class short name for one class.

    Resolution order, most reliable last so it wins:
      1. declared property type (skipped when generic, e.g. BaseModel)
      2. constructor-promoted properties
      3. `$this->Prop = $param` where $param has a concrete constructor type
    """
    types: dict[str, str] = {}

    # 1. declared property types
    for m in _TYPED_PROP_RE.finditer(class_source):
        t = _short(m.group("type"))
        if t not in GENERIC_TYPES:
            types[m.group("prop")] = t

    ctor = _CTOR_RE.search(class_source)
    if not ctor:
        return types
    params_src = ctor.group("params")

    # 2. promoted constructor properties
    for m in _PROMOTED_RE.finditer(params_src):
        t = _short(m.group("type"))
        if t not in GENERIC_TYPES:
            types[m.group("prop")] = t

    # 3. assignments from typed constructor params -- the authoritative case
    param_types = {
        m.group("name"): _short(m.group("type"))
        for m in _TYPED_PARAM_RE.finditer(params_src)
    }
    for m in _ASSIGN_RE.finditer(class_source):
        t = param_types.get(m.group("param"), "")
        if t and t not in GENERIC_TYPES:
            types[m.group("prop")] = t

    return types


def build_local_types(method_source: str) -> dict[str, str]:
    """Map local variable name -> class, from `app(X::class)` and `new X(`."""
    local: dict[str, str] = {}
    for m in _LOCAL_CONTAINER_RE.finditer(method_source):
        local[m.group("var")] = _short(m.group("cls"))
    for m in _LOCAL_NEW_RE.finditer(method_source):
        local[m.group("var")] = _short(m.group("cls"))
    return local


def resolve_calls(
    method_source: str,
    property_types: dict[str, str],
    own_class: str,
) -> list[dict[str, object]]:
    """
    Every method call in this body whose receiver class we can name.

    Returns [{target_class, method, confidence, via}, ...] de-duplicated on
    (target_class, method). Per-call-site edges would multiply the graph without
    adding information -- the same repository method calls the same helper
    dozens of times.
    """
    out: dict[tuple[str, str], dict[str, object]] = {}

    def record(cls: str, method: str, confidence: float, via: str) -> None:
        if not cls or not method:
            return
        key = (cls, method)
        prev = out.get(key)
        if prev is None or confidence > float(prev["confidence"]):
            out[key] = {
                "target_class": cls,
                "method": method,
                "confidence": confidence,
                "via": via,
            }

    # $this->Prop->method()  -- resolved through the property map
    for m in _PROP_CALL_RE.finditer(method_source):
        cls = property_types.get(m.group("prop"), "")
        if cls:
            record(cls, m.group("method"), 0.9, "property")

    # $this->method()  -- same class (or an ancestor; still the best guess)
    prop_names = set(property_types)
    for m in _SELF_CALL_RE.finditer(method_source):
        name = m.group("method")
        if name in prop_names:
            continue  # that was a property access, handled above
        record(own_class, name, 0.8, "this")

    # Foo::bar()
    for m in _STATIC_CALL_RE.finditer(method_source):
        record(_short(m.group("cls")), m.group("method"), 0.7, "static")

    # $local->method() where $local came from app(X::class) or new X()
    local = build_local_types(method_source)
    if local:
        for m in _VAR_CALL_RE.finditer(method_source):
            cls = local.get(m.group("var"), "")
            if cls:
                record(cls, m.group("method"), 0.75, "local")

    return list(out.values())


def find_property_query_calls(
    method_source: str, property_types: dict[str, str]
) -> list[tuple[str, str]]:
    """
    `$this->Prop->queryMethod(...)` pairs, for table-access attribution.

    Returns [(class_short, method), ...].
    """
    hits: set[tuple[str, str]] = set()
    for m in _PROP_CALL_RE.finditer(method_source):
        cls = property_types.get(m.group("prop"), "")
        if cls:
            hits.add((cls, m.group("method")))
    return sorted(hits)

"""
CakePHP AST Extractor.

Walks the AST from the parser and produces node/edge model instances
ready for the graph writer. Coordinates all convention resolvers.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from phpkg.indexer.parser import (
    Node,
    extract_classes,
    extract_methods,
    extract_namespace,
    extract_use_statements,
    find_nodes_by_type,
    get_node_text,
    parse_php_file_path,
)
from phpkg.indexer.resolver.associations import resolve_associations
from phpkg.indexer.resolver.inflector import Inflector
from phpkg.indexer.resolver.mixins import resolve_mixins
from phpkg.indexer.resolver.routes import (
    convention_route,
    resolve_convention_routes,
)
from phpkg.indexer.resolver.views import (
    extract_elements_used,
    extract_helpers_used,
    extract_layout,
    extract_template_vars,
    resolve_template_path,
)
from phpkg.models.edges import (
    CallsMethodEdge,
    ContainsEdge,
    DefinesClassEdge,
    ExtendsEdge,
    FetchesTableEdge,
    HasActionEdge,
    HasMethodEdge,
    RendersTemplateEdge,
    UsesBehaviorEdge,
    UsesHelperArrayEdge,
)
from phpkg.models.nodes import (
    ActionNode,
    BehaviorNode,
    CellNode,
    CommandNode,
    ComponentNode,
    ControllerNode,
    EntityNode,
    FileNode,
    HelperNode,
    MethodNode,
    MiddlewareNode,
    OrmTableNode,
    TestCaseNode,
    ViewTemplateNode,
    make_node_id,
)

_inflector = Inflector()


# ---------------------------------------------------------------------------
# File type detection
# ---------------------------------------------------------------------------
_FILE_TYPE_PATTERNS = [
    (r"Controller\.php$", "controller"),
    # CakePHP 3+ ORM Table model
    (r"Table\.php$", "model"),
    # CakePHP 2 Model (app/Model/*.php)
    (r"app[\\/]Model[\\/].+\.php$", "model_v2"),
    (r"Entity[\\/]", "entity"),
    (r"Behavior\.php$", "behavior"),
    (r"Component\.php$", "component"),
    (r"Helper\.php$", "helper"),
    (r"(?:templates|Template)[\\/]", "view"),
    # CakePHP 2 View templates
    (r"app[\\/]View[\\/].+\.ctp$", "view_v2"),
    (r"Middleware\.php$", "middleware"),
    (r"Cell\.php$", "cell"),
    # CakePHP 3+ Command
    (r"Command\.php$", "command"),
    # CakePHP 2 Shell
    (r"app[\\/]Console[\\/]Command[\\/].+Shell\.php$", "shell_v2"),
    # CakePHP 2 Task
    (r"app[\\/]Console[\\/]Command[\\/]Task[\\/].+\.php$", "task_v2"),
    (r"(?:Test|TestCase)\.php$", "test"),
    (r"config[\\/]", "config"),
    (r"\.php$", "php"),
]


def detect_file_type(file_path: str) -> str:
    """Classify a PHP file by its CakePHP role."""
    for pattern, file_type in _FILE_TYPE_PATTERNS:
        if re.search(pattern, file_path):
            return file_type
    return "other"


# ---------------------------------------------------------------------------
# Main extraction entrypoint
# ---------------------------------------------------------------------------
class ExtractionResult:
    """Container for extracted nodes and edges."""

    def __init__(self):
        self.nodes: list[Any] = []
        self.edges: list[Any] = []

    def add_node(self, node: Any) -> None:
        self.nodes.append(node)

    def add_edge(self, edge: Any) -> None:
        self.edges.append(edge)


def extract_file(
    file_path: str,
    project_root: str,
    file_hash: str = "",
    cake_version: int = 4,
    ctx=None,
) -> ExtractionResult:
    """
    Extract all graph nodes and edges from a single PHP file.

    This is the main extraction entrypoint. It:
    1. Parses the file with tree-sitter
    2. Detects the file type (controller, model, view, etc.)
    3. Extracts classes, methods, properties
    4. Runs convention resolvers
    5. Returns all nodes and edges

    Args:
        file_path: Absolute path to the PHP file.
        project_root: Root of the CakePHP project.
        file_hash: xxhash64 of the file content.
        cake_version: CakePHP major version (3, 4, or 5).
        ctx: Optional project-level CakeContext. Required to emit CALLS_METHOD
            and $uses/loadModel bindings, since resolving `$this->Alias->method()`
            depends on facts from other files.
    """
    result = ExtractionResult()
    rel_path = str(Path(file_path).relative_to(project_root))
    file_type = detect_file_type(rel_path)

    # --- File node ---
    # `lines` lets a caller judge whether reading the file is even viable
    # before doing it -- the biggest files here are 18k-34k lines.
    try:
        line_count = sum(1 for _ in open(file_path, "rb"))
    except OSError:
        line_count = 0

    file_node = FileNode(
        path=file_path,
        relative_path=rel_path,
        file_type=file_type,
        file_hash=file_hash,
        lines=line_count,
    )
    file_node.compute_id(rel_path)
    result.add_node(file_node)

    # Skip non-PHP files
    if not file_path.endswith((".php", ".ctp")):
        return result

    # --- Parse ---
    try:
        tree = parse_php_file_path(file_path)
    except Exception:
        return result

    root = tree.root_node
    namespace = extract_namespace(root)
    uses = extract_use_statements(root)
    classes = extract_classes(root)

    # --- Process each class ---
    for cls in classes:
        class_name = cls["name"]
        parent_class = cls["parent_class"]
        fqn = f"{namespace}\\{class_name}" if namespace else class_name

        # Determine what kind of CakePHP class this is
        if file_type == "controller" or class_name.endswith("Controller"):
            _extract_controller(
                result,
                cls,
                class_name,
                fqn,
                file_node,
                parent_class,
                project_root,
                cake_version,
            )
        elif file_type == "model" or class_name.endswith("Table"):
            _extract_orm_table(
                result,
                cls,
                class_name,
                fqn,
                file_node,
                parent_class,
            )
        elif file_type == "entity":
            _extract_entity(result, cls, class_name, fqn, file_node)
        elif file_type == "behavior" or class_name.endswith("Behavior"):
            _extract_behavior(result, cls, class_name, fqn, file_node)
        elif file_type == "component" or class_name.endswith("Component"):
            _extract_component(result, cls, class_name, fqn, file_node)
        elif file_type == "helper" or class_name.endswith("Helper"):
            _extract_helper(result, cls, class_name, fqn, file_node)
        elif file_type == "middleware" or class_name.endswith("Middleware"):
            _extract_middleware(result, cls, class_name, fqn, file_node)
        elif file_type == "cell" or class_name.endswith("Cell"):
            _extract_cell(result, cls, class_name, fqn, file_node)
        elif file_type == "command" or class_name.endswith("Command"):
            _extract_command(result, cls, class_name, fqn, file_node)
        elif file_type == "test" or class_name.endswith("Test"):
            _extract_test(result, cls, class_name, fqn, file_node)
        # CakePHP 2 model (app/Model/*.php, extends AppModel)
        elif file_type == "model_v2" or class_name == "AppModel":
            _extract_v2_model(result, cls, class_name, fqn, file_node, file_type)
        # CakePHP 2 Shell
        elif file_type == "shell_v2" or class_name.endswith("Shell"):
            _extract_v2_shell(result, cls, class_name, fqn, file_node)
        # CakePHP 2 Shell Task
        elif file_type == "task_v2" or class_name.endswith("Task"):
            _extract_v2_task(result, cls, class_name, fqn, file_node)
        else:
            # Generic class — just extract methods
            _extract_generic_methods(result, cls, class_name, fqn, file_node)

        # EXTENDS edge
        if parent_class:
            result.add_edge(
                ExtendsEdge(
                    from_id=make_node_id(_node_type_for_class(class_name), fqn),
                    to_id=make_node_id(
                        _node_type_for_class(parent_class), parent_class
                    ),
                    parent_fqn=parent_class,
                )
            )

        # CALLS_METHOD + model bindings. Needs the project-level CakeContext to
        # resolve `$this->User->Managerole->find()`, so it only runs when the
        # caller supplied one.
        if ctx is not None:
            _extract_cake_calls(result, cls, class_name, fqn, ctx)

    # Handle template files
    if file_type == "view":
        _extract_view_template(result, file_path, rel_path, project_root)
    elif file_type == "view_v2":
        _extract_v2_template(result, file_path, rel_path, project_root)

    # Handle route files (CakePHP 2: app/Config/routes.php, CakePHP 3+: config/routes.php)
    if rel_path.endswith("routes.php"):
        _extract_routes(result, file_path, cake_version)

    return result


# ---------------------------------------------------------------------------
# Extraction helpers by class type
# ---------------------------------------------------------------------------
def _node_type_for_class(class_name: str) -> str:
    """Map class name to node type."""
    if class_name.endswith("Controller"):
        return "Controller"
    elif class_name.endswith("Table"):
        return "OrmTable"
    elif class_name.endswith("Behavior"):
        return "Behavior"
    elif class_name.endswith("Component"):
        return "Component"
    elif class_name.endswith("Helper"):
        return "Helper"
    elif class_name.endswith("Middleware"):
        return "Middleware"
    elif class_name.endswith("Cell"):
        return "Cell"
    elif class_name.endswith("Command"):
        return "Command"
    elif class_name.endswith("Shell"):
        return "Shell"
    elif class_name.endswith("Task"):
        return "Task"
    elif class_name.endswith("Test"):
        return "TestCase"
    elif class_name == "AppModel":
        return "Model"
    return "Method"


def _extract_controller(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
    parent_class: str,
    project_root: str,
    cake_version: int,
) -> None:
    """Extract a controller and its actions."""
    # Detect prefix from file path or namespace
    prefix = ""
    if "/Controller/" in file_node.path:
        parts = file_node.relative_path.split("/Controller/")
        if len(parts) > 1:
            sub = parts[1].rsplit("/", 1)
            if len(sub) > 1:
                prefix = sub[0]

    ctrl = ControllerNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
        prefix=prefix,
        parent_class=parent_class,
    )
    ctrl.compute_id(fqn)
    result.add_node(ctrl)

    # CONTAINS + DEFINES edges
    result.add_edge(
        ContainsEdge(
            from_id=file_node.node_id,
            to_id=ctrl.node_id,
        )
    )
    result.add_edge(
        DefinesClassEdge(
            from_id=file_node.node_id,
            to_id=ctrl.node_id,
        )
    )

    # Extract actions (public methods)
    methods = extract_methods(cls["node"])
    action_names = []

    for method in methods:
        method_name = method["name"]
        is_public = method["visibility"] == "public"

        # Method node (always)
        method_fqn = f"{fqn}::{method_name}"
        m = MethodNode(
            name=method_name,
            fqn=method_fqn,
            file_path=file_node.path,
            class_name=class_name,
            visibility=method["visibility"],
            is_static=method["is_static"],
            return_type=method.get("return_type", ""),
            parameters=method.get("parameters", []),
            docblock=method.get("docblock", ""),
            start_line=method["start_line"],
            end_line=method["end_line"],
        )
        m.compute_id(method_fqn)
        result.add_node(m)
        result.add_edge(HasMethodEdge(from_id=ctrl.node_id, to_id=m.node_id))

        # Action node (public, non-magic methods)
        if is_public and not method_name.startswith("_"):
            action_names.append(method_name)
            route_path = convention_route(class_name, method_name, prefix)
            template_path = resolve_template_path(
                class_name,
                method_name,
                project_root,
                prefix=prefix,
                cake_version=cake_version,
            )
            template_vars = extract_template_vars(method["node"])

            action = ActionNode(
                name=method_name,
                controller_fqn=fqn,
                http_methods=["GET"],
                route_path=route_path,
                template_path=template_path or "",
                parameters=method.get("parameters", []),
                is_public=True,
            )
            action.compute_id(f"{fqn}::{method_name}")
            result.add_node(action)
            result.add_edge(
                HasActionEdge(
                    from_id=ctrl.node_id,
                    to_id=action.node_id,
                )
            )

            # RENDERS_TEMPLATE edge
            if template_path:
                tpl_id = make_node_id("ViewTemplate", template_path)
                result.add_edge(
                    RendersTemplateEdge(
                        from_id=action.node_id,
                        to_id=tpl_id,
                    )
                )

    # Convention routes
    routes = resolve_convention_routes(
        class_name,
        action_names,
        prefix=prefix,
    )
    for route_node, route_edge in routes:
        result.add_node(route_node)
        result.add_edge(route_edge)

    # Component loading
    mixins = resolve_mixins(class_name, cls["node"], "Controller")
    for mixin in mixins:
        if mixin["edge"]:
            result.add_edge(mixin["edge"])

    # CakePHP 2 array-based $components / $helpers declarations
    if cake_version <= 2:
        from phpkg.indexer.resolver.v2_components import (
            resolve_v2_components,
            resolve_v2_helpers,
        )

        comp_edges = resolve_v2_components(class_name, cls["node"])
        for edge in comp_edges:
            result.add_edge(edge)
        helper_names = resolve_v2_helpers(class_name, cls["node"])
        for h_name in helper_names:
            h_id = make_node_id("Helper", h_name)
            result.add_edge(UsesHelperArrayEdge(from_id=ctrl.node_id, to_id=h_id))

    # ClassRegistry::init() resolution (CakePHP 2)
    if cake_version <= 2:
        for method in methods:
            method_fqn = f"{fqn}::{method['name']}"
            cr_calls = resolve_class_registry_calls(method["node"])
            for call in cr_calls:
                model_name = call["model"]
                method_id = make_node_id("Method", method_fqn)
                model_id = make_node_id("Model", model_name)
                result.add_edge(
                    FetchesTableEdge(
                        from_id=method_id,
                        to_id=model_id,
                        confidence=1.0,
                    )
                )


def _extract_orm_table(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
    parent_class: str,
) -> None:
    """Extract an ORM Table model."""
    db_table = _inflector.db_table_name(class_name)
    entity_class = _inflector.singularize(class_name.replace("Table", ""))

    table_node = OrmTableNode(
        name=class_name,
        fqn=fqn,
        db_table_name=db_table,
        entity_class=entity_class,
        file_path=file_node.path,
        primary_key="id",
    )
    table_node.compute_id(fqn)
    result.add_node(table_node)

    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=table_node.node_id))
    result.add_edge(
        DefinesClassEdge(from_id=file_node.node_id, to_id=table_node.node_id)
    )

    # Extract methods
    methods = extract_methods(cls["node"])
    for method in methods:
        method_fqn = f"{fqn}::{method['name']}"
        m = MethodNode(
            name=method["name"],
            fqn=method_fqn,
            file_path=file_node.path,
            class_name=class_name,
            visibility=method["visibility"],
            is_static=method["is_static"],
            return_type=method.get("return_type", ""),
            parameters=method.get("parameters", []),
            docblock=method.get("docblock", ""),
            start_line=method["start_line"],
            end_line=method["end_line"],
        )
        m.compute_id(method_fqn)
        result.add_node(m)
        result.add_edge(HasMethodEdge(from_id=table_node.node_id, to_id=m.node_id))

    # ORM associations
    assoc_edges = resolve_associations(class_name, cls["node"])
    for edge in assoc_edges:
        result.add_edge(edge)

    # Behavior loading
    mixins = resolve_mixins(class_name, cls["node"], "OrmTable")
    for mixin in mixins:
        if mixin["edge"]:
            result.add_edge(mixin["edge"])


def _extract_entity(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract an Entity class."""
    entity = EntityNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    entity.compute_id(fqn)
    result.add_node(entity)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=entity.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=entity.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Entity", entity.node_id
    )


def _extract_behavior(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a Behavior class."""
    behavior = BehaviorNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    behavior.compute_id(fqn)
    result.add_node(behavior)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=behavior.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=behavior.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Behavior", behavior.node_id
    )


def _extract_component(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a Component class."""
    comp = ComponentNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    comp.compute_id(fqn)
    result.add_node(comp)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=comp.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=comp.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Component", comp.node_id
    )


def _extract_helper(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a Helper class."""
    helper = HelperNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    helper.compute_id(fqn)
    result.add_node(helper)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=helper.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=helper.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Helper", helper.node_id
    )


def _extract_middleware(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a Middleware class."""
    mw = MiddlewareNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    mw.compute_id(fqn)
    result.add_node(mw)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=mw.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=mw.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Middleware", mw.node_id
    )


def _extract_cell(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a Cell class."""
    cell = CellNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    cell.compute_id(fqn)
    result.add_node(cell)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=cell.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=cell.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Cell", cell.node_id
    )


def _extract_command(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a Command class."""
    cmd = CommandNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    cmd.compute_id(fqn)
    result.add_node(cmd)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=cmd.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=cmd.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Command", cmd.node_id
    )


def _extract_test(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a TestCase class."""
    tc = TestCaseNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    tc.compute_id(fqn)
    result.add_node(tc)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=tc.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=tc.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "TestCase", tc.node_id
    )


def _extract_generic_methods(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
    parent_node_type: str | None = None,
    parent_node_id: str | None = None,
) -> None:
    """Extract methods from any class and add HAS_METHOD edges."""
    methods = extract_methods(cls["node"])
    for method in methods:
        method_fqn = f"{fqn}::{method['name']}"
        m = MethodNode(
            name=method["name"],
            fqn=method_fqn,
            file_path=file_node.path,
            class_name=class_name,
            visibility=method["visibility"],
            is_static=method["is_static"],
            return_type=method.get("return_type", ""),
            parameters=method.get("parameters", []),
            docblock=method.get("docblock", ""),
            start_line=method["start_line"],
            end_line=method["end_line"],
        )
        m.compute_id(method_fqn)
        result.add_node(m)

        if parent_node_id:
            result.add_edge(
                HasMethodEdge(
                    from_id=parent_node_id,
                    to_id=m.node_id,
                )
            )


def _extract_view_template(
    result: ExtractionResult,
    file_path: str,
    rel_path: str,
    project_root: str,
) -> None:
    """Extract a view template file."""
    try:
        content = Path(file_path).read_text(errors="ignore")
    except Exception:
        return

    template = ViewTemplateNode(
        name=Path(file_path).stem,
        path=file_path,
        template_vars=[],
        helpers_used=extract_helpers_used(content),
        elements_used=extract_elements_used(content),
        extends_layout=extract_layout(content),
    )
    template.compute_id(file_path)
    result.add_node(template)


# ---------------------------------------------------------------------------
# CakePHP 2-specific extraction functions
# ---------------------------------------------------------------------------


def _extract_v2_model(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
    file_type: str,
) -> None:
    """Extract a CakePHP 2 Model (extends AppModel, in app/Model/)."""
    from phpkg.indexer.resolver.inflector import Inflector
    from phpkg.models.edges import (
        ContainsEdge,
        DefinesClassEdge,
    )
    from phpkg.models.nodes import ModelNode

    inflector = Inflector()
    # An explicit $useTable overrides the inflected name. 690 of the models here
    # declare one, so relying on inflection alone mis-names most of them -- and
    # the table name is the key the Laravel graph joins on.
    class_text = get_node_text(cls["node"])
    use_table_match = re.search(
        r"\$useTable\s*=\s*['\"]([A-Za-z0-9_]+)['\"]", class_text
    )
    if use_table_match:
        db_table = use_table_match.group(1)
        table_source = "useTable"
    else:
        db_table = inflector.db_table_name(class_name)
        table_source = "inflected"

    model_node = ModelNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
        db_table_name=db_table,
        primary_key="id",
    )
    model_node.compute_id(fqn)
    result.add_node(model_node)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=model_node.node_id))
    result.add_edge(
        DefinesClassEdge(from_id=file_node.node_id, to_id=model_node.node_id)
    )

    # Join point with the Laravel graph. Both stacks front the same schema, so
    # the physical table is the only identifier they agree on -- 594 of the
    # tables in this repo are referenced from both sides.
    if db_table:
        from phpkg.models.edges import MapsToTableEdge
        from phpkg.models.nodes import DbTableNode

        table_node = DbTableNode(name=db_table)
        table_node.compute_id(f"table:{db_table}")
        result.add_node(table_node)
        result.add_edge(
            MapsToTableEdge(
                from_id=model_node.node_id,
                to_id=table_node.node_id,
                from_label="Model",
                to_label="DbTable",
                source=table_source,
            )
        )

    # Extract methods
    methods = extract_methods(cls["node"])
    for method in methods:
        method_fqn = f"{fqn}::{method['name']}"
        m = MethodNode(
            name=method["name"],
            fqn=method_fqn,
            file_path=file_node.path,
            class_name=class_name,
            visibility=method["visibility"],
            is_static=method["is_static"],
            return_type=method.get("return_type", ""),
            parameters=method.get("parameters", []),
            docblock=method.get("docblock", ""),
            start_line=method["start_line"],
            end_line=method["end_line"],
        )
        m.compute_id(method_fqn)
        result.add_node(m)
        result.add_edge(HasMethodEdge(from_id=model_node.node_id, to_id=m.node_id))

        # ClassRegistry::init() calls within model methods
        cr_calls = resolve_class_registry_calls(method["node"])
        for call in cr_calls:
            model_name = call["model"]
            method_id = make_node_id("Method", method_fqn)
            model_id = make_node_id("Model", model_name)
            result.add_edge(
                FetchesTableEdge(
                    from_id=method_id,
                    to_id=model_id,
                    confidence=1.0,
                )
            )

    # Resolve CakePHP 2 array-based associations
    from phpkg.indexer.resolver.v2_associations import resolve_v2_associations

    assoc_edges = resolve_v2_associations(class_name, cls["node"])
    for edge in assoc_edges:
        result.add_edge(edge)

    # Resolve CakePHP 2 actsAs behaviors
    _resolve_v2_behaviors(result, class_name, cls["node"])


def _extract_v2_shell(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a CakePHP 2 Shell (app/Console/Command/*Shell.php)."""
    from phpkg.models.nodes import ShellNode

    shell = ShellNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    shell.compute_id(fqn)
    result.add_node(shell)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=shell.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=shell.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Shell", shell.node_id
    )


def _extract_v2_task(
    result: ExtractionResult,
    cls: dict,
    class_name: str,
    fqn: str,
    file_node: FileNode,
) -> None:
    """Extract a CakePHP 2 Shell Task (app/Console/Command/Task/*.php)."""
    from phpkg.models.nodes import TaskNode

    task = TaskNode(
        name=class_name,
        fqn=fqn,
        file_path=file_node.path,
    )
    task.compute_id(fqn)
    result.add_node(task)
    result.add_edge(ContainsEdge(from_id=file_node.node_id, to_id=task.node_id))
    result.add_edge(DefinesClassEdge(from_id=file_node.node_id, to_id=task.node_id))
    _extract_generic_methods(
        result, cls, class_name, fqn, file_node, "Task", task.node_id
    )


def _extract_v2_template(
    result: ExtractionResult,
    file_path: str,
    rel_path: str,
    project_root: str,
) -> None:
    """Extract a CakePHP 2 view template (app/View/*.ctp)."""
    try:
        content = Path(file_path).read_text(errors="ignore")
    except Exception:
        return

    # CakePHP 2 uses $this->set() for variables, $this->element() for elements
    # $this->Html, $this->Form for helpers
    # Extract template vars from $this->set('key', ...) calls
    from phpkg.models.nodes import ViewTemplateNode

    vars_found = re.findall(
        r"\$this->set\s*\(\s*['\"]([^'\"]+)['\"]",
        content,
    )

    template = ViewTemplateNode(
        name=Path(file_path).stem,
        path=file_path,
        template_vars=vars_found,
        helpers_used=extract_helpers_used(content),
        elements_used=extract_elements_used(content),
        extends_layout=extract_layout(content),
    )
    template.compute_id(file_path)
    result.add_node(template)


def _extract_routes(
    result: ExtractionResult,
    file_path: str,
    cake_version: int,
) -> None:
    """
    Extract route definitions from a routes.php file.

    Handles both CakePHP 2 (Router::connect) and CakePHP 3+ ($routes->connect) syntax.
    """
    try:
        content = Path(file_path).read_text(errors="ignore")
    except Exception:
        return

    routes: list[tuple[Any, Any]] = []

    if cake_version <= 2:
        from phpkg.indexer.resolver.v2_routes import parse_v2_routes_file

        routes = parse_v2_routes_file(content)
    else:
        from phpkg.indexer.parser import parse_php_file
        from phpkg.indexer.resolver.routes import parse_routes_file

        tree = parse_php_file(content)
        route_nodes = parse_routes_file(tree.root_node)
        routes = [(r, None) for r in route_nodes]

    for route_node, route_edge in routes:
        result.add_node(route_node)
        if route_edge:
            result.add_edge(route_edge)


def _resolve_v2_behaviors(
    result: ExtractionResult,
    class_name: str,
    class_node: Node,
) -> None:
    """Resolve CakePHP 2 $actsAs behaviors from a Model class."""
    from phpkg.indexer.parser import (
        find_first_node_by_type,
        get_node_text,
    )

    for prop_node in find_nodes_by_type(class_node, "property_declaration"):
        # Find $actsAs
        prop_name = None
        for child in prop_node.children:
            if child.type == "property_element":
                var_node = find_first_node_by_type(child, "variable_name")
                if var_node:
                    prop_name = get_node_text(var_node).lstrip("$")
                break

        if prop_name != "actsAs":
            continue

        # Extract behavior names
        for child in prop_node.children:
            if child.type == "property_element":
                value_node = None
                for sub in child.children:
                    if sub.is_named and sub.type not in ("variable_name",):
                        value_node = sub
                        break

                if value_node:
                    _extract_behavior_names(result, value_node, class_name)


def _extract_behavior_names(
    result: ExtractionResult,
    value_node: Node,
    class_name: str,
) -> None:
    """Extract behavior names from an array value (tree-sitter AST)."""
    from phpkg.indexer.parser import get_node_text
    from phpkg.models.nodes import make_node_id

    # Collect string values from the array
    behaviors: list[str] = []

    # Check for array elements
    for elem in find_nodes_by_type(value_node, "array_element_initializer"):
        for child in elem.children:
            if child.type in ("string", "encapsed_string"):
                name = get_node_text(child).strip("'\"")
                if name:
                    if not name.endswith("Behavior"):
                        name = name + "Behavior"
                    behaviors.append(name)

    # Also check direct strings
    if not behaviors:
        for child in value_node.children:
            if child.type in ("string", "encapsed_string"):
                name = get_node_text(child).strip("'\"")
                if name:
                    if not name.endswith("Behavior"):
                        name = name + "Behavior"
                    behaviors.append(name)

    from_id = make_node_id("Model", class_name)
    for b_name in behaviors:
        to_id = make_node_id("Behavior", b_name)
        result.add_edge(
            UsesBehaviorEdge(
                from_id=from_id,
                to_id=to_id,
            )
        )


# ---------------------------------------------------------------------------
# ClassRegistry::init() resolver (CakePHP 2)
# ---------------------------------------------------------------------------
def resolve_class_registry_calls(
    method_node: Node,
) -> list[dict]:
    """
    Resolve ClassRegistry::init('ModelName') calls.

    Returns list of FetchesTableEdge-compatible dicts.
    """
    from phpkg.indexer.parser import get_node_text

    results: list[dict] = []
    for node in find_nodes_by_type(method_node, "scoped_call_expression"):
        text = get_node_text(node)
        if "ClassRegistry::init" in text or "class_registry::init" in text.lower():
            # Extract the first argument
            match = re.search(r"init\s*\(\s*['\"]([^'\"]+)['\"]", text)
            if match:
                model_name = match.group(1)
                results.append(
                    {
                        "model": model_name,
                        "from_id": None,  # resolved by caller
                        "to_id": None,
                    }
                )
    return results


# ---------------------------------------------------------------------------
# CALLS_METHOD + model bindings (CakePHP 2)
# ---------------------------------------------------------------------------
def _extract_cake_calls(result, cls, class_name: str, fqn: str, ctx) -> None:
    """
    Emit CALLS_METHOD, FETCHES_TABLE for model bindings, and READS_TABLE/
    WRITES_TABLE for table access -- for one class.

    CallsMethodEdge had been imported by this module since the beginning and
    never once instantiated, so the CALLS_METHOD table was always empty and
    get_callers/get_callees/blast_radius returned nothing.

    READS_TABLE/WRITES_TABLE were never emitted for CakePHP at all -- only
    Laravel had them. That silently broke the cross-stack tools for the
    CakePHP side: table_consumers showed zero CakePHP readers for every table,
    and cross_stack_blast_radius returned "no table access found" / LOW risk
    for any Controller origin (confirmed on UsersController, which touches
    `users` hundreds of times), because a Controller only ever gets a
    class-level FETCHES_TABLE edge to a Model, never its own table edge.
    """
    from phpkg.indexer.cake.receivers import resolve_calls, resolve_model_bindings
    from phpkg.indexer.cake.tables import find_table_access
    from phpkg.models.edges import (
        FetchesTableEdge,
        ReadsTableEdge,
        WritesTableEdge,
    )
    from phpkg.models.nodes import DbTableNode

    label = _node_type_for_class(class_name)
    class_text = get_node_text(cls["node"])

    # $uses / loadModel() bindings -- ~1,144 sites the old extractor ignored
    # entirely; only ClassRegistry::init() was handled.
    if label == "Controller":
        ctrl_id = make_node_id("Controller", fqn)
        for binding in resolve_model_bindings(class_text, class_name, ctx):
            result.add_edge(
                FetchesTableEdge(
                    from_id=ctrl_id,
                    to_id=make_node_id("Model", binding["model"]),
                    from_label="Controller",
                    to_label="Model",
                    confidence=1.0,
                )
            )

    for method in extract_methods(cls["node"]):
        mname = method["name"]
        if not mname:
            continue
        from_id = make_node_id("Method", f"{fqn}::{mname}")
        body = get_node_text(method["node"])
        for call in resolve_calls(body, class_name, ctx):
            target_fqn = f"{call['target_class']}::{call['method']}"
            to_id = make_node_id("Method", target_fqn)
            if to_id == from_id:
                continue  # self-recursion adds no navigational value
            result.add_edge(
                CallsMethodEdge(
                    from_id=from_id,
                    to_id=to_id,
                    from_label="Method",
                    to_label="Method",
                    confidence=float(call["confidence"]),
                )
            )

        for acc in find_table_access(body, class_name, ctx):
            table = str(acc["table"])
            table_node = DbTableNode(name=table)
            table_node.compute_id(f"table:{table}")
            result.add_node(table_node)
            edge_cls = WritesTableEdge if acc["is_write"] else ReadsTableEdge
            result.add_edge(
                edge_cls(
                    from_id=from_id,
                    to_id=table_node.node_id,
                    from_label="Method",
                    to_label="DbTable",
                    confidence=float(acc["confidence"]),
                    via=str(acc["via"]),
                )
            )

"""Minimal self-check: fails if critical logic breaks. Run: python3 _smoke.py"""

import re
import sys

# 1. Verify _node_type_for_class
from cake_kg.indexer.extractor import _node_type_for_class

assert _node_type_for_class("MarginsController") == "Controller"
assert _node_type_for_class("MarginsTable") == "OrmTable"
assert _node_type_for_class("Margin") == "Method"  # bare class → Method fallback
assert (
    _node_type_for_class("AppModel") == "Model"
)  # ponytail: was returning Method, fixed
assert _node_type_for_class("TimestampBehavior") == "Behavior"
assert _node_type_for_class("SessionComponent") == "Component"
assert _node_type_for_class("BackupShell") == "Shell"
assert _node_type_for_class("SendEmailTask") == "Task"

# 2. Verify file type patterns match expected CakePHP 2 paths
from cake_kg.indexer.extractor import _FILE_TYPE_PATTERNS


def detect(path):
    for pat, ft in _FILE_TYPE_PATTERNS:
        if re.search(pat, path):
            return ft
    return "other"


assert detect("app/Model/Margin.php") == "model_v2"
assert detect("app/Console/Command/BackupShell.php") == "shell_v2"
assert detect("app/Console/Command/Task/SendEmailTask.php") == "task_v2"
assert detect("app/View/Margins/index.ctp") == "view_v2"
assert detect("src/Controller/MarginsController.php") == "controller"
assert detect("vendor/something/Shell.php") != "shell_v2"  # ponytail: tightened pattern

# 3. Verify resolve_class_registry_calls doesn't crash (arity fix)
# Can't easily test without a tree-sitter tree, but at least check it's callable
import inspect

from cake_kg.indexer.extractor import resolve_class_registry_calls

sig = inspect.signature(resolve_class_registry_calls)
assert len(sig.parameters) == 1  # ponytail: was 3 params, now 1

print("smoke OK: all assertions pass")

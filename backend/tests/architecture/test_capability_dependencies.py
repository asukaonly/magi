"""Check capability ownership independently of the backend package graph."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from _shared.source_imports import imported_names

_ROOT = Path(__file__).resolve().parents[3]
_BACKEND = _ROOT / "backend/src"
_SDK = _ROOT / "sdk/src"
_BUNDLED = _ROOT / "plugins"
_CATALOG = "magi.tools.builtin.catalog"
_DYNAMIC = {"__import__", "import_module"}


def _violations(
    source: str, *, package: str, implementation: str | None = None, entry: bool = False,
) -> set[str]:
    """Allow internal edges only. Dynamic import targets cannot be statically checked."""
    violations = set()
    for name in imported_names(source, package=package):
        if not (name == "magi" or name.startswith("magi.")):
            continue
        if implementation and (name == implementation or name.startswith(implementation + ".")):
            continue
        if entry and name in {_CATALOG, f"{_CATALOG}.CORE_TOOL_CLASSES"}:
            continue
        violations.add(name)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module in {"builtins", "importlib"}:
            violations.update(item.name for item in node.names if item.name in _DYNAMIC)
        if isinstance(node, ast.Attribute) and node.attr in _DYNAMIC:
            violations.add(node.attr)
        if isinstance(node, ast.Name) and node.id == "__import__":
            violations.add(node.id)
        if entry and isinstance(node, ast.Import) and any(item.name == _CATALOG for item in node.names):
            violations.add(_CATALOG)
    return violations


@pytest.mark.parametrize("source,allowed", [
    ("from .helper import read as r", True),
    ("import magi_plugin_sdk.tools as tools", True),
    ("# import magi.core\ns = 'magi.config'", True),
    ("if TYPE_CHECKING:\n    import magi.new_package", False),
    ("from .. import registry", False),
    ("from ... import config as c", False),
    ("from ..code_agent import settings", False),
    ("def f():\n    import magi.core as core", False),
    ("import magi.tools.builtin_extra", False),
    ("import importlib as il\nil.import_module(name)", False),
    ("from importlib import import_module as load\nload('magi')", False),
    ("from builtins import __import__ as load", False),
    ("__import__('magi')", False),
])
def test_capability_dependency_rule(source, allowed):
    name = "magi.tools.builtin"
    assert (not _violations(source, package=name, implementation=name)) == allowed


@pytest.mark.parametrize("source,allowed", [
    ("from magi.tools.builtin.catalog import CORE_TOOL_CLASSES", True),
    ("from magi.tools.builtin.catalog import FileReadTool", False),
    ("import magi.tools.builtin.catalog as catalog", False),
    ("from magi.tools import registry", False),
])
def test_only_the_inventory_is_a_bundled_plugin_entry(source, allowed):
    assert (not _violations(source, package="plugin", entry=True)) == allowed


@pytest.mark.parametrize("root,scope,implementation", [
    (_BACKEND, "magi/tools/builtin", "magi.tools.builtin"),
    (_BACKEND, "magi/tools/code_agent", "magi.tools.code_agent"),
    (_SDK, "magi_plugin_sdk", None),
    (_BUNDLED, ".", None),
])
def test_capability_import_boundaries(root, scope, implementation):
    paths = sorted((root / scope).rglob("*.py"))
    assert paths
    errors = []
    for path in paths:
        package = ".".join(path.relative_to(root).parts[:-1])
        source = path.read_text(encoding="utf-8")
        edges = _violations(
            source, package=package, implementation=implementation,
            entry=path == _BUNDLED / "core-tools/plugin.py",
        )
        if implementation and path == root / scope / "__init__.py":
            edges.update(imported_names(source, package=package) - {"__future__", "__future__.annotations"})
        if edges:
            errors.append(f"{path.relative_to(_ROOT)}: {sorted(edges)}")
    assert not errors, "\n".join(errors)

"""The open core stands alone: everything ``back/app`` imports is in ``back/app``.

The cloud edition (``back/cloud/app``, see ``app/edition.py``) answers the same paths with its own modules,
so a core module that reads a name only the cloud one has works here and breaks in the open edition. This
reads the source alone, so it holds in whichever edition the suite runs.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

BACK = Path(__file__).resolve().parents[3]
CORE = BACK / "app"
CLOUD = BACK / "cloud" / "app"


def _modules(root: Path) -> dict[str, Path]:
    found = {}
    for path in root.rglob("*.py"):
        parts = list(path.relative_to(root).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        found[".".join(["app", *parts])] = path
    return found


def _names(tree: ast.Module) -> set[str] | None:
    """What a module defines at its top level; None when it cannot be read (``import *``, ``__getattr__``)."""
    names: set[str] = {"__name__", "__file__", "__doc__", "__all__", "__path__"}

    def walk(body):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names.update((a.asname or a.name).split(".")[0] for a in node.names)
            else:
                for child in ast.walk(node):
                    if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                        names.add(child.id)
                for part in ("body", "orelse", "finalbody"):
                    walk(getattr(node, part, []) or [])
                for handler in getattr(node, "handlers", []):
                    walk(handler.body)

    walk(tree.body)
    return None if {"*", "__getattr__"} & names else names


def _missing(core: dict[str, Path]) -> list[str]:
    trees = {mod: ast.parse(path.read_text()) for mod, path in core.items()}
    defined = {mod: _names(tree) for mod, tree in trees.items()}

    def has(mod: str, name: str) -> bool:
        if f"{mod}.{name}" in core:
            return True
        # ``__getattr__`` / ``import *``: at least the text names it.
        return re.search(rf"\b{name}\b", core[mod].read_text()) is not None if defined[mod] is None else name in defined[mod]

    problems = []
    for mod, tree in trees.items():
        package = mod if core[mod].name == "__init__.py" else mod.rpartition(".")[0]
        aliases: dict[str, set[str]] = {}  # one name may stand for a module each in two functions
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.split(".")[0] != "app":
                        continue
                    if a.name not in core:
                        problems.append(f"{mod}:{node.lineno} imports {a.name}")
                    elif a.asname:
                        aliases.setdefault(a.asname, set()).add(a.name)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    head = package.split(".")[: len(package.split(".")) - node.level + 1]
                    base = ".".join([*head, *([base] if base else [])])
                if base.split(".")[0] != "app":
                    continue
                if base not in core:
                    # A folder with no __init__ is still a package; its modules are checked by name.
                    if not (CORE.parent / base.replace(".", "/")).is_dir():
                        problems.append(f"{mod}:{node.lineno} imports {base}")
                        continue
                for a in node.names:
                    if a.name == "*":
                        continue
                    if f"{base}.{a.name}" in core:
                        aliases.setdefault(a.asname or a.name, set()).add(f"{base}.{a.name}")
                    elif base not in core or not has(base, a.name):
                        problems.append(f"{mod}:{node.lineno} imports {base}.{a.name}")
        bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        bound |= {a.arg for n in ast.walk(tree) if isinstance(n, ast.arguments)
                  for a in (*n.args, *n.kwonlyargs, *n.posonlyargs)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id in aliases and node.value.id not in bound
                    and not any(has(m, node.attr) for m in aliases[node.value.id])):
                problems.append(f"{mod}:{node.lineno} reads {min(aliases[node.value.id])}.{node.attr}")
    return problems


def test_the_core_imports_only_itself():
    missing = _missing(_modules(CORE))
    assert not missing, "\n".join(["Only the cloud edition has these:", *sorted(missing)])


@pytest.mark.skipif(not CLOUD.is_dir(), reason="the open edition alone")
def test_the_core_never_names_the_cloud_folder():
    named = [
        f"{path.relative_to(BACK)}:{node.lineno}"
        for path in CORE.rglob("*.py")
        if "cloud" in (source := path.read_text())
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        and any(n.split(".")[0] == "cloud" for n in (
            [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]))
    ]
    assert not named


@pytest.mark.skipif(not CLOUD.is_dir(), reason="the open edition alone")
def test_the_cores_sql_names_no_cloud_table():
    """A hand-written statement passes the import check and fails only on the open edition's database: a
    disconnect answered 500 there over ``UPDATE profile_audit_runs``."""
    cloud = {
        name for path in (CLOUD / "models").glob("*.py")
        for name in re.findall(r'__tablename__\s*=\s*"(\w+)"', path.read_text())
    }
    assert cloud
    statement = re.compile(rf"\b(?:FROM|JOIN|UPDATE|INTO|TABLE)\s+({'|'.join(sorted(cloud))})\b")
    named = [f"{path.relative_to(BACK)}: {m.group(0)}"
             for path in CORE.rglob("*.py") for m in statement.finditer(path.read_text())]
    assert not named, "\n".join(named)

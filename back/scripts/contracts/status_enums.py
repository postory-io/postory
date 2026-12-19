"""The ``status_enums`` extractor from the "Contract extractors" section of
``scripts/dump_contracts.py``.

Includes the scope/binding walk this contract needs and nothing else does: the
``status`` column is a bare string, so its values have to be recovered from the
places the app writes and compares them.
"""

from __future__ import annotations

import ast
from typing import Any, Iterator, Optional

from ._index import AppIndex
from ._resolver import LiteralResolver
from ._support import _kwarg, _strings

# The three status columns are plain ``String(20)`` (no Postgres enum), so they
# are reconstructed from the app rather than reflected from the database.
STATUS_MODELS: dict[str, str] = {
    "post": "Post",
    "scheduled_post": "ScheduledPost",
    "publish_task": "PublishTask",
}


def _declared_status_enums() -> dict[str, set[str]]:
    """Status values declared as a ``str, Enum`` in ``app.schemas``."""
    import enum
    import importlib
    import pkgutil

    import app.schemas as schemas_pkg

    by_class: dict[str, set[str]] = {}
    for info in pkgutil.iter_modules(schemas_pkg.__path__):
        module = importlib.import_module(f"app.schemas.{info.name}")
        for name, obj in vars(module).items():
            if isinstance(obj, type) and issubclass(obj, enum.Enum) and obj.__module__ == module.__name__:
                by_class[name] = {str(member.value) for member in obj}
    return by_class


def _model_classes() -> dict[str, Any]:
    import app.models as models_pkg

    return {name: getattr(models_pkg, name) for name in STATUS_MODELS.values()}


def _column_defaults(model: Any) -> set[str]:
    column = model.__table__.columns["status"]
    out: set[str] = set()
    if column.default is not None and getattr(column.default, "is_scalar", False):
        out |= _strings(column.default.arg)
    if column.server_default is not None:
        text = getattr(column.server_default.arg, "text", column.server_default.arg)
        out |= {str(text).strip("'")}
    return out


_SCOPE_TYPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _own_statements(scope: ast.AST) -> Iterator[ast.AST]:
    """Nodes belonging to ``scope`` itself — nested function bodies excluded."""
    for child in ast.iter_child_nodes(scope):
        if isinstance(child, _SCOPE_TYPES):
            continue
        yield child
        yield from _own_statements(child)


def _child_scopes(scope: ast.AST) -> Iterator[ast.AST]:
    """Scopes nested directly inside ``scope`` (not inside a deeper one)."""
    for child in ast.iter_child_nodes(scope):
        if isinstance(child, _SCOPE_TYPES):
            yield child
        else:
            yield from _child_scopes(child)


def _query_subjects(node: ast.expr) -> set[Optional[str]]:
    """The entity each ``.query(<entity>)`` in ``node`` selects.

    ``None`` marks a query whose subject is not one of the tracked models, which
    is the case that matters: an expression can mention a tracked model in a
    *filter* while selecting something else entirely.
    """
    wanted = set(STATUS_MODELS.values())
    subjects: set[Optional[str]] = set()
    for sub in ast.walk(node):
        if not (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr == "query"
            and sub.args
        ):
            continue
        first = sub.args[0]
        base = first.value if isinstance(first, ast.Attribute) else first  # Post.id -> Post
        name = base.id if isinstance(base, ast.Name) else None
        subjects.add(name if name in wanted else None)
    return subjects


def _model_of(node: ast.expr, bindings: dict[str, str]) -> Optional[str]:
    """The single tracked model an expression is about, if exactly one.

    ``db.query(PublishTask).filter(...).first()`` -> ``PublishTask``.
    ``stale`` (already bound to ``PublishTask``) -> ``PublishTask``.
    Anything mentioning two models, or none, -> ``None``.

    A query's SELECT entity wins over anything its filters mention: rows out of
    ``db.query(PostMedia).filter(~exists().where(ScheduledPost.status.in_(...)))``
    are ``PostMedia``, not ``ScheduledPost``, and binding the name to the model
    that merely appears in the subquery is how ``PostMedia``'s ``removed`` used to
    land in the ``scheduled_post`` contract.
    """
    subjects = _query_subjects(node)
    if subjects:
        tracked = {s for s in subjects if s is not None}
        # Untracked SELECT entity, or more than one — say nothing rather than guess.
        if None in subjects or len(tracked) != 1:
            return None
        return next(iter(tracked))

    wanted = set(STATUS_MODELS.values())
    names: set[str] = set()
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Name):
            continue
        if sub.id in wanted:
            names.add(sub.id)
        elif sub.id in bindings:
            names.add(bindings[sub.id])
    return next(iter(names)) if len(names) == 1 else None


def _scope_bindings(scope: ast.AST, inherited: dict[str, str]) -> dict[str, str]:
    """Local names that provably hold one of the tracked models.

    Deliberately narrow: a plain ``x = <expr about exactly one model>``, a
    ``for x in <same>``, or an ``x: Model`` annotation. Tuple unpacking and
    comprehension targets are NOT bound — ``row, conn = durable_rows[id]`` says
    nothing about ``row``'s type, and guessing there is how ``PostMedia``'s
    ``uploaded`` ends up filed as a ``Post`` status.
    """
    bindings = dict(inherited)
    for node in _own_statements(scope):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                model = _model_of(node.value, bindings)
                if model:
                    bindings[target.id] = model
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            model = _model_of(node.annotation, bindings)
            if model:
                bindings[node.target.id] = model
        elif isinstance(node, (ast.For, ast.AsyncFor)) and isinstance(node.target, ast.Name):
            model = _model_of(node.iter, bindings)
            if model:
                bindings[node.target.id] = model
    return bindings


def status_enums(index: AppIndex, resolver: LiteralResolver) -> dict[str, list[str]]:
    """Every value the ``status`` column of the three post-pipeline tables can hold.

    Three sources, unioned, because none of the three is complete on its own:
      1. the ``str, Enum`` the schema declares (``PostStatus``, ``ScheduledPostStatus``);
      2. the column's ``default`` / ``server_default``;
      3. an AST walk — literals written to or compared against the column, either
         through the mapped class (``ScheduledPost.status == "published"``) or
         through a local variable provably holding one (``pt.status = ...``).

    ``PublishTask`` has no declared enum at all, so (3) is the only thing that
    sees ``success`` — it is reachable only as an argument to a status-setting
    helper, via the resolver's parameter propagation.
    """
    declared = _declared_status_enums()
    models = _model_classes()
    found: dict[str, set[str]] = {}
    for key, class_name in STATUS_MODELS.items():
        values = set(declared.get(f"{class_name}Status", set()))
        values |= _column_defaults(models[class_name])
        found[key] = values

    by_class = {v: k for k, v in STATUS_MODELS.items()}

    def status_target(node: ast.expr, bindings: dict[str, str]) -> Optional[str]:
        """Model whose ``status`` column ``node`` reads/writes, if any."""
        if not isinstance(node, ast.Attribute) or node.attr != "status":
            return None
        base = node.value
        if isinstance(base, ast.Name):
            if base.id in by_class:
                return base.id
            return bindings.get(base.id)
        return None

    def visit(modname: str, scope: ast.AST, inherited: dict[str, str]) -> None:
        bindings = _scope_bindings(scope, inherited)

        def record(model: str, value_node: ast.expr) -> None:
            found[by_class[model]] |= resolver.resolve(modname, value_node)

        for node in _own_statements(scope):
            if isinstance(node, ast.Call):
                # ``Model(status="pending")``
                name = index.callee(modname, node)
                if name in by_class:
                    kw = _kwarg(node, "status")
                    if kw is not None:
                        record(name, kw)
                # ``<status>.in_((...))`` / ``.notin_(...)``
                if isinstance(node.func, ast.Attribute) and node.func.attr in ("in_", "notin_"):
                    model = status_target(node.func.value, bindings)
                    if model and node.args:
                        record(model, node.args[0])
            elif isinstance(node, ast.Assign) and node.value is not None:
                # ``pt.status = "failed"``
                for target in node.targets:
                    model = status_target(target, bindings)
                    if model:
                        record(model, node.value)
            elif isinstance(node, ast.Compare):
                # ``row.status == "success"``
                model = status_target(node.left, bindings)
                if model:
                    for comparator in node.comparators:
                        record(model, comparator)

        for child in _child_scopes(scope):
            visit(modname, child, bindings)

    for modname, tree in index.trees.items():
        visit(modname, tree, {})

    return {key: sorted(values) for key, values in found.items()}

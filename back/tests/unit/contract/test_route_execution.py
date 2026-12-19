"""Wholly synchronous SQLAlchemy handlers must run in FastAPI's worker pool.

An async endpoint receiving a synchronous DB session with no asynchronous
work runs its own DB calls or delegated synchronous services on the request loop. Keep its body synchronous, or extract a sync
use case and await the shared off-loop runner. Mixed async handlers require a
separate review; this invariant makes no claim about them.
"""

import ast

from app.edition import source_files, source_path


HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


def _route(node: ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in HTTP_METHODS
        for decorator in node.decorator_list
    )


def _asynchronous_work(node: ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(child, (ast.Await, ast.AsyncFor, ast.AsyncWith, ast.Yield, ast.YieldFrom))
        or isinstance(child, ast.comprehension) and child.is_async
        for child in ast.walk(node)
    )


def test_wholly_synchronous_db_handlers_use_the_worker_pool():
    offenders = []
    for path in source_files("api/routes"):
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if not isinstance(node, ast.AsyncFunctionDef) or not _route(node):
                continue
            if _asynchronous_work(node):
                continue
            receives_db = any(
                arg.arg == "db"
                or arg.annotation is not None and any(
                    isinstance(part, ast.Name) and part.id in {"DbSession", "Session"}
                    for part in ast.walk(arg.annotation)
                )
                for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            )
            calls_db = any(
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and isinstance(child.func.value, ast.Name)
                and child.func.value.id == "db"
                for child in ast.walk(node)
            )
            if receives_db or calls_db:
                offenders.append(f"{source_path(path)}:{node.lineno} {node.name}")
    assert not offenders, (
        "Blocking SQLAlchemy handlers need sync def or an awaited off-loop use case: "
        + ", ".join(offenders)
    )

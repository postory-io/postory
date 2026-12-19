"""No Celery task module may import the HTTP route layer at module level.

Such an import costs two things:

1. **An import cycle.** Importing any submodule of `app.api.routes` first runs the
   package `__init__`, which wires *every* router — and one of them (`sessions`)
   imports `app.tasks.agent`. So `app.tasks.agent -> app.celery_app -> <the task
   module> -> app.api.routes -> ... -> sessions -> app.tasks.agent` closes a loop,
   and `import app.tasks.agent` on its own raises ImportError, which breaks a narrow
   pytest selection that collects an agent test first.
2. **Every Celery worker imports the whole FastAPI route tree at boot** — including
   `agent-worker`, which is isolated from the API on purpose.

Shared helpers live in `app.services`: tasks may depend on it, never reach back
through `app.api`.
"""

import ast

from app.edition import source_files



def _module_level_imports(tree: ast.Module) -> list[str]:
    """Dotted names imported at module scope only (function-local ones are fine)."""
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def test_no_task_module_imports_the_route_layer():
    offenders: list[str] = []
    for path in source_files("tasks"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for name in _module_level_imports(tree):
            if name == "app.api" or name.startswith("app.api."):
                offenders.append(f"{path.name}: {name}")

    assert not offenders, (
        "Celery task modules must not import app.api.* at module level — it closes "
        "an import cycle back into app.tasks and drags the whole route tree into "
        "every worker. Move the shared code to app/services/ instead. Offenders: "
        + ", ".join(offenders)
    )

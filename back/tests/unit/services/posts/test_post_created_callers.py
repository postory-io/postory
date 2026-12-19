"""Every caller of the posts service's ``create_post`` fires ``post_created``.

``post_created`` is not fired inside ``services.posts.create_post``: each caller fires it
after the commit, with its own source. ``mcp/reply_plan_ops._draft_for`` called
``create_post`` and never the emitter, so every reply draft (chat and AI app) went without
``post_created`` for weeks (fixed). This guard reads ``app/`` without importing it
and fails for any next caller that forgets.

The unit is the function that calls ``create_post``. It passes when it calls an emitter —
directly, inside a nested def, or through a same-module helper that does — or, when it is
itself a same-module helper (``drafts_ops._create_post``), when every function in the module
that calls it passes. A legitimate exception goes into ``ALLOWED`` with its reason.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.edition import source_files, source_path


#: The modules whose ``create_post`` is the posts service's (blog's is not).
POSTS_MODULES = {"app.services.posts", "app.services.posts.crud"}

#: The emitters: the event itself, its best-effort wrapper, the route module's alias.
EMITTERS = {"capture_post_created", "capture_post_created_safe", "_capture_post_created"}

#: ``"<module>:<function qualname>"`` of a caller that may skip ``post_created``, each with
#: why.
ALLOWED: dict[str, str] = {
    "app.services.post_sets:create_draft": "its one caller, the route post_sets.py, fires it after the commit",
    "app.services.post_set_edit:_as_a_draft": "the draft is only read for its accounts and rolled back",
}


def _module_name(path: Path) -> tuple[str, bool]:
    parts = source_path(path).with_suffix("").parts
    is_package = parts[-1] == "__init__"
    return ".".join(parts[:-1] if is_package else parts), is_package


def _aliases(tree: ast.Module, module: str, is_package: bool) -> dict[str, str]:
    """Every imported name in the module (any depth) → the dotted path it stands for."""
    package = module if is_package else module.rsplit(".", 1)[0]
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    names[alias.asname] = alias.name
                else:
                    head = alias.name.split(".", 1)[0]
                    names[head] = head
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = ".".join(package.split(".")[: len(package.split(".")) - node.level + 1])
                if node.module:
                    base += "." + node.module
            else:
                base = node.module or ""
            for alias in node.names:
                names[alias.asname or alias.name] = f"{base}.{alias.name}"
    return names


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = _dotted(node.value)
        return f"{inner}.{node.attr}" if inner else None
    return None


def _resolve(dotted: str, aliases: dict[str, str]) -> str:
    head, _, rest = dotted.partition(".")
    base = aliases.get(head, head)
    return f"{base}.{rest}" if rest else base


def _called_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _is_posts_create(call: ast.Call, aliases: dict[str, str], unresolved: list[str]) -> bool:
    if _called_name(call) != "create_post":
        return False
    dotted = _dotted(call.func)
    if dotted is None:  # e.g. ``factory().create_post(...)``: name it here to judge it
        unresolved.append(ast.unparse(call.func))
        return False
    target = _resolve(dotted, aliases)
    owner = target.rsplit(".", 1)[0] if "." in target else ""
    if owner in POSTS_MODULES:
        return True
    if "." not in dotted and dotted not in aliases:
        return False  # a local ``create_post`` (a route handler's own name), not an import
    if owner.startswith("app.services.posts") or not owner.startswith("app."):
        unresolved.append(f"{dotted} -> {target}")
    return False


class _Function:
    def __init__(self, qualname: str, node: ast.AST):
        self.qualname = qualname
        self.creates: list[int] = []  # lines of posts ``create_post`` calls
        self.emits = False
        self.calls: set[str] = set()  # same-module names it calls
        self.node = node


def _functions(tree: ast.Module) -> dict[str, _Function]:
    """Top-level functions and class methods; a nested def counts as its outer function."""
    found: dict[str, _Function] = {"<module>": _Function("<module>", tree)}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found[node.name] = _Function(node.name, node)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    found[f"{node.name}.{item.name}"] = _Function(f"{node.name}.{item.name}", item)
    return found


def _module_offenders(source: str, module: str, is_package: bool = False) -> tuple[list[str], list[str]]:
    tree = ast.parse(source)
    aliases = _aliases(tree, module, is_package)
    functions = _functions(tree)
    unresolved: list[str] = []
    owned: set[int] = set()
    for qualname, fn in functions.items():
        if qualname == "<module>":
            continue
        for node in ast.walk(fn.node):
            if isinstance(node, ast.Call):
                owned.add(id(node))
                name = _called_name(node)
                if _is_posts_create(node, aliases, unresolved):
                    fn.creates.append(node.lineno)
                if name in EMITTERS:
                    fn.emits = True
                if isinstance(node.func, ast.Name):
                    fn.calls.add(node.func.id)
                elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                        and node.func.value.id in ("self", "cls"):
                    fn.calls.update(q for q in functions if q.endswith(f".{node.func.attr}"))
    top = functions["<module>"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and id(node) not in owned:
            if _is_posts_create(node, aliases, unresolved):
                top.creates.append(node.lineno)
            if _called_name(node) in EMITTERS:
                top.emits = True

    emits_memo: dict[str, bool] = {}

    def emits(qualname: str, seen: frozenset = frozenset()) -> bool:
        if qualname in emits_memo:
            return emits_memo[qualname]
        if qualname in seen:
            return False
        fn = functions[qualname]
        result = fn.emits or any(
            emits(callee, seen | {qualname}) for callee in fn.calls if callee in functions
        )
        emits_memo[qualname] = result
        return result

    def covered(qualname: str, seen: frozenset = frozenset()) -> bool:
        if emits(qualname):
            return True
        short = qualname.rsplit(".", 1)[-1]
        callers = [q for q, fn in functions.items()
                   if q != qualname and q != "<module>" and (short in fn.calls or qualname in fn.calls)]
        if not callers or qualname in seen:
            return False
        return all(covered(caller, seen | {qualname}) for caller in callers)

    offenders = []
    for qualname, fn in functions.items():
        if fn.creates and f"{module}:{qualname}" not in ALLOWED and not covered(qualname):
            offenders.append(f"{module}:{qualname} (create_post at line {', '.join(map(str, fn.creates))})")
    return offenders, unresolved


def _app_modules():
    for path in source_files():
        module, is_package = _module_name(path)
        yield path, module, is_package


def test_every_create_post_caller_fires_post_created():
    offenders: list[str] = []
    unresolved: list[str] = []
    callers = 0
    for path, module, is_package in _app_modules():
        source = path.read_text(encoding="utf-8")
        if "create_post" not in source:
            continue
        found, odd = _module_offenders(source, module, is_package)
        offenders += found
        unresolved += [f"{module}: {u}" for u in odd]
        tree = ast.parse(source)
        aliases = _aliases(tree, module, is_package)
        callers += sum(
            1 for n in ast.walk(tree) if isinstance(n, ast.Call) and _is_posts_create(n, aliases, [])
        )
    assert callers >= 4, "the scan found too few create_post calls; it no longer reads the code"
    assert not unresolved, (
        "A create_post call this guard cannot place (posts service or not?): import it by name "
        "or teach POSTS_MODULES:\n" + "\n".join(unresolved)
    )
    assert not offenders, (
        "These call services.posts.create_post but never fire post_created "
        "(capture_post_created_safe after the commit, unless created.replayed), "
        "or add them to ALLOWED with why:\n" + "\n".join(offenders)
    )


def test_allowlist_names_live_callers():
    """A stale ``ALLOWED`` entry would silently cover a future function of the same name."""
    live = set()
    for path, module, is_package in _app_modules():
        source = path.read_text(encoding="utf-8")
        if "create_post" in source:
            tree = ast.parse(source)
            live |= {f"{module}:{q}" for q in _functions(tree)}
    assert not set(ALLOWED) - live, sorted(set(ALLOWED) - live)


@pytest.mark.parametrize(("source", "offends"), [
    # The bug: the service called, the emitter never.
    ("from app.services import posts as posts_service\n"
     "def draft(db, u, d):\n    return posts_service.create_post(db, u, d)\n", True),
    # Fired directly.
    ("from app.services import posts as posts_service\n"
     "from app.services.posts.created_event import capture_post_created_safe\n"
     "def draft(db, u, d):\n    c = posts_service.create_post(db, u, d)\n"
     "    capture_post_created_safe(db=db, user=u, post=c.post)\n", False),
    # Fired through a same-module helper (reply_plan_ops._capture_created).
    ("from app.services.posts import create_post\n"
     "def _cap(c):\n    capture_post_created_safe(post=c.post)\n"
     "def draft(db, u, d):\n    c = create_post(db, u, d)\n    _cap(c)\n", False),
    # A creating helper whose one caller fires (drafts_ops._create_post).
    ("from app.services.posts import crud\n"
     "def _make(db, u, d):\n    return crud.create_post(db, u, d)\n"
     "def write(db, u, d):\n    c = _make(db, u, d)\n    capture_post_created(post=c.post)\n", False),
    # ... and one whose caller does not.
    ("from app.services.posts import crud\n"
     "def _make(db, u, d):\n    return crud.create_post(db, u, d)\n"
     "def write(db, u, d):\n    return _make(db, u, d)\n", True),
    # A nested emitter (studio_drafts.save_session_post's ``capture``).
    ("from app.services.posts import create_post\n"
     "def save(db, u, d):\n    c = create_post(db, u, d)\n"
     "    def capture(n):\n        capture_post_created_safe(post=c.post, media_count=n)\n"
     "    capture(0)\n", False),
    # Blog's create_post is not the posts service's.
    ("from app.services import blog as blog_service\n"
     "def admin(db, d):\n    return blog_service.create_post(db, d, 1)\n", False),
])
def test_guard_cases(source, offends):
    offenders, unresolved = _module_offenders(source, "app.mcp.sample")
    assert not unresolved
    assert bool(offenders) is offends, offenders

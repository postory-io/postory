"""Keep service and persistence code independent of the HTTP route implementation.

The agent runner once imported posts helpers from a route at call time; a
module-level-only task check could not see it. Scan every static import depth,
including relative imports, without loading the application or heavy AI packages.
"""

import ast

import pytest

from app.edition import source_files, source_path

SERVICE_LAYERS = ('services', 'tasks', 'utils', 'models', 'schemas')


def _imports(tree: ast.Module, module: str, is_package: bool) -> list[tuple[int, str]]:
    imports: list[tuple[int, str]] = []
    package = module if is_package else module.rsplit('.', 1)[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package.split('.')[:len(package.split('.')) - node.level + 1]
                base = '.'.join(base_parts)
                if node.module:
                    base += '.' + node.module
            else:
                base = node.module or ''
            imports.append((node.lineno, base))
            imports.extend((node.lineno, f'{base}.{alias.name}') for alias in node.names)
    return imports


def _route_imports(source: str, module: str, is_package: bool = False) -> list[tuple[int, str]]:
    return [(line, name) for line, name in _imports(ast.parse(source), module, is_package)
            if name == 'app.api.routes' or name.startswith('app.api.routes.')]


def test_service_layers_do_not_import_routes():
    offenders = []
    for layer in SERVICE_LAYERS:
        for path in source_files(layer):
            relative = source_path(path)
            module = '.'.join(relative.with_suffix('').parts)
            is_package = path.name == '__init__.py'
            if is_package:
                module = module.removesuffix('.__init__')
            for line, name in _route_imports(path.read_text(encoding='utf-8'), module, is_package):
                offenders.append(f'{relative}:{line}: {name}')
    assert not offenders, (
        'Services, tasks, utilities, models and schemas must not import HTTP routes; '
        'move shared behavior into services or utilities instead:\n' + '\n'.join(offenders)
    )


@pytest.mark.parametrize(('source', 'module', 'is_package'), [
    ('import app.api.routes.posts', 'app.services.runner', False),
    ('def call():\n    from app.api.routes.posts import sync', 'app.services.runner', False),
    ('if True:\n    from app.api import routes', 'app.tasks.runner', False),
    ('from ..api.routes import posts', 'app.services.runner', False),
    ('from ...api import routes', 'app.services.feature.runner', False),
    ('from ..api.routes import posts', 'app.services', True),
])
def test_route_import_detection_covers_nested_and_relative_forms(source, module, is_package):
    assert _route_imports(source, module, is_package)


@pytest.mark.parametrize('source', [
    'from app.services.posts import sync_shadow_thread_text',
    'from . import posts',
    'from ..models.post import Post',
])
def test_service_dependencies_remain_allowed(source):
    assert not _route_imports(source, 'app.services.runner')

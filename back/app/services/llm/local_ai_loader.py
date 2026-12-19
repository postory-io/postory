"""Discover the development adapter, including Celery's nonstandard import path."""
import importlib
import importlib.util
import logging
import sys
import threading
from pathlib import Path
from typing import Any

from app.services.llm.local_ai_access import allowed_providers
logger = logging.getLogger(__name__)

_ADAPTER: Any = None
_ADAPTER_READ = False
_LOCK = threading.Lock()


def _import_adapter() -> Any:
    try:
        return importlib.import_module("local_ai")
    except ImportError:
        pass
    # A Celery worker has its working directory on sys.path only while it loads the app (celery's
    # import_from_cwd), so the adapter beside app/ is not importable by name in its tasks (the image
    # task drew nothing, "not importable: off"). Load it from its file, as the package it is; absent — every image
    # — it stays off.
    init = Path(__file__).resolve().parents[3] / "local_ai" / "__init__.py"
    if not init.is_file():
        return None
    spec = importlib.util.spec_from_file_location("local_ai", init, submodule_search_locations=[str(init.parent)])
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules["local_ai"] = module
    try:
        spec.loader.exec_module(module)
    except ImportError:
        sys.modules.pop("local_ai", None)
        return None
    return module


def adapter() -> Any:
    """Import only for a user who explicitly enabled at least one provider, where the mode is on."""
    if not allowed_providers():
        return None
    return load()


def load() -> Any:
    """The adapter package, imported once; None where it is absent (every production cloud image)."""
    global _ADAPTER, _ADAPTER_READ

    if not _ADAPTER_READ:
        with _LOCK:
            if not _ADAPTER_READ:
                _ADAPTER = _import_adapter()
                _ADAPTER_READ = True
                if _ADAPTER is None:
                    logger.warning("[LOCAL_AI] The optional subscription adapter could not be imported: off")
    return _ADAPTER

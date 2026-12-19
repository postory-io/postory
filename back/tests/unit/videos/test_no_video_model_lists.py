"""No video model or tool named outside its card.

What a video model, upscaler or changer is and takes lives in its card in ``services/videos/catalog/``; code reads it
through the registry (``model_for(role)``, ``models_taking(capability)``, ``chat_keys()``, ``DEFAULT_*``). A string
in ``app/`` naming a model's id, a retired id or a tool's key is that knowledge copied — the next model change misses
it. This scan fails on one, unless it is allowlisted below with the reason it cannot read the registry.
"""

from __future__ import annotations

import ast

from app.edition import source_files, source_path
from app.services.videos.catalog import registry


#: Ids that name a model or tool wherever they appear in a string.
_IDS = {*registry.GENERATORS, *registry.SUBSCRIPTION_MODELS, *registry.RETIRED,
        *(u.id for u in registry.UPSCALERS.values()), *(c.id for c in registry.CHANGERS.values())}
_IDS = {i for i in _IDS if "/" in i or "-" in i}
#: Keys that are a model or tool only when a whole string is just them ("flux" is a word too).
_KEYS = {*registry.UPSCALERS, *registry.CHANGERS, *registry.RETIRED, *registry.chat_keys(),
         *(m.chat_key for m in registry.SUBSCRIPTION_MODELS.values())}

#: ``(path under app/, the string)`` -> why it stays.
ALLOWED: dict[tuple[str, str], str] = {
    # The bridge's contract (which provider makes which subscription model): the registry checks its cards against it.
    ("services/llm/local_ai_contracts.py", "grok-subscription-video"): "the local bridge's contract the cards match",
    # FLUX 3.1 Image: the picture model's own chat key, the same word as the video tools' key.
    ("agents/graph/pipeline/image_planner.py", "flux"): "an image model's key",
    ("agents/graph/pipeline/plan_actions.py", "flux"): "an image model's key",
}


def _hits() -> list[tuple[str, int, str]]:
    found = []
    for path in source_files():
        rel = source_path(path).relative_to("app").as_posix()
        if rel.startswith("services/videos/catalog/"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            text = node.value
            named = text if text in _KEYS else next((i for i in _IDS if i in text), None)
            if named and (rel, named) not in ALLOWED:
                found.append((rel, node.lineno, named))
    return found


def test_no_video_model_or_tool_is_named_outside_its_card():
    hits = _hits()
    assert not hits, "read it from services/videos/catalog/registry instead:\n" + "\n".join(
        f"  app/{rel}:{line} names {named!r}" for rel, line, named in hits)

"""Historical subscription billing facts, independent of today's enabled models or readiness."""
from __future__ import annotations

import json
from typing import Any, Mapping, Optional

from app.plans import SUBSCRIPTION_PART
from app.services.llm.local_ai_contracts import PROVIDER_OF

SUB = "sub"
#: What a turn's parts are priced by, never an act of its own (``plans.turn_price``).
PRICE_KEYS = frozenset({"model", "post_models"})
BILLING_KEY = "_turn_billing"


# These fields share the queue state's lifetime: active hashes do not expire and terminal hashes
# retain every field for turn_queue.TERMINAL_TTL. A checkpoint never creates or renews a hash.
_CHECKPOINT = """
if redis.call('HGET', KEYS[1], 'state') ~= 'running' then return 0 end
if redis.call('HGET', KEYS[1], 'user_id') ~= ARGV[1] then return 0 end
if redis.call('HGET', KEYS[1], 'session_id') ~= ARGV[2] then return 0 end
local old = tonumber(redis.call('HGET', KEYS[1], 'billing_sequence') or '-1')
if old >= tonumber(ARGV[3]) then return 0 end
redis.call('HSET', KEYS[1], 'billing_sequence', ARGV[3], 'billing', ARGV[4])
return 1
"""


def checkpoint(facts: Mapping[str, Any], user_id: str, session_id: str) -> bool:
    from app.services.task_redis import get_redis
    from app.services.turn_queue import state_key

    task = facts.get("task_id")
    if not task:
        return False
    return bool(get_redis().eval(_CHECKPOINT, 1, state_key(str(task)), str(user_id), session_id,
                                int(facts["sequence"]), json.dumps(dict(facts))))


def read_checkpoint(task_id: str, user_id: str, session_id: str) -> Optional[dict[str, Any]]:
    from app.services.task_redis import get_redis
    from app.services.turn_queue import state_key

    record = get_redis().hgetall(state_key(task_id))
    if record.get("user_id") != str(user_id) or record.get("session_id") != session_id:
        return None
    try:
        facts = json.loads(record.get("billing") or "null")
    except (ValueError, TypeError):
        return None
    return facts if isinstance(facts, dict) and facts.get("task_id") == task_id else None


def parts_of(charges: Optional[Mapping[str, Any]], versions: int = 0, *, free_versions: int = 0,
             chat_sub: Optional[str] = None, calls: Optional[Mapping[str, int]] = None,
             provider: Optional[str] = None, call_providers: Optional[Mapping[str, Mapping[str, int]]] = None,
             model: Optional[str] = None) -> dict[str, Any]:
    """Priced acts beside the explicit providers, acts and answered calls that cost nothing.

    ``calls`` without a provider is a legacy fact: retain it without guessing from its model id.
    Single-provider records keep their legacy shape; multiple providers have ``providers``.
    ``model`` prices the message, and each written post whose act names no writer of its own (:data:`PRICE_KEYS`).
    """
    parts: dict[str, Any] = {"network_versions": versions} if versions else {}
    if model and model not in PROVIDER_OF:  # a subscription's own model has no price: its paid acts cost the default's
        parts["model"] = model
    free: dict[str, Any] = {"chat": 1} if chat_sub else {}
    providers: list[str] = []

    def add(name: Optional[str]) -> None:
        if name and name not in providers:
            providers.append(name)

    add(chat_sub)
    for entry in (charges or {}).values():
        part = entry.get("part") if isinstance(entry, dict) else None
        if part and entry.get(SUB):
            add(entry[SUB])
            free[part] = int(free.get(part) or 0) + 1
        elif part == "youtube":
            parts.setdefault("youtube", []).append(float(entry.get("seconds") or 0))
        elif part:
            parts[part] = int(parts.get(part) or 0) + 1
            if part == "posts" and entry.get("model"):
                parts.setdefault("post_models", []).append(entry["model"])
    if free_versions:
        free["network_versions"] = free_versions
    if calls:
        free["calls"] = dict(calls)
        # Prefer actual answered-call facts over the engine after one-off settings were restored.
        if call_providers:
            if len(call_providers) > 1:
                free["call_providers"] = {p: dict(by_model) for p, by_model in call_providers.items()}
            for name in call_providers:
                add(name)
        else:
            add(provider)
    if len(providers) == 1:
        free["provider"] = providers[0]
    elif providers:
        free["providers"] = providers
    if free:
        parts[SUBSCRIPTION_PART] = free
    return parts


def photo_parts(charges: Optional[Mapping[str, Any]], **subscription: Any) -> dict[str, Any]:
    kept = {key: entry for key, entry in (charges or {}).items()
            if isinstance(entry, dict) and (entry.get("part") == "photos" or entry.get(SUB))}
    return parts_of(kept, **subscription)


def stopped_parts(photos: int, model_slug: Optional[str], calls: Optional[Mapping[str, int]] = None,
                  acts: Optional[Mapping[str, Mapping[str, Any]]] = None, *,
                  billing: Optional[Mapping[str, Any]] = None,
                  call_providers: Optional[Mapping[str, Mapping[str, int]]] = None) -> dict[str, Any]:
    """Reconstruct historical photos and message payment; mode off never erases saved facts."""
    from app.services.llm import local_ai_contracts as local_ai

    facts = billing or {}
    sub = (facts.get("chat_provider") if billing is not None
           else local_ai.PROVIDER_OF.get(model_slug or ""))
    if facts.get("paid_chat"):
        sub = None
    read = {str(key): dict(entry) for key, entry in (acts or {}).items()} if photos else {}
    for n in range(len(read), photos):
        read[f"photo:read-{n}"] = {"part": "photos", **({SUB: sub} if sub else {})}
    return parts_of(read, chat_sub=sub, calls=calls or facts.get("calls"),
                    call_providers=call_providers or facts.get("call_providers"),
                    model=model_slug or facts.get("model_slug"))


def history(state: Any, model_slug: Optional[str] = None, *,
            user_id: Optional[str] = None, session_id: Optional[str] = None) -> dict[str, Any]:
    """Saved provenance for this task, else a legacy effective model captured before restoration."""
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.agents.slug_compat import turn_model_slug
    state = state or {}
    record = state.get(TURN_RECORD_KEY) or {}
    task_id = record.get("task_id")
    if task_id and user_id is not None and session_id is not None:
        if facts := read_checkpoint(str(task_id), user_id, session_id):
            return facts
    saved = state.get(BILLING_KEY)
    if isinstance(saved, dict) and record.get("task_id") and saved.get("task_id") == record["task_id"]:
        return dict(saved)
    slug = model_slug or turn_model_slug(state)
    return {"task_id": record.get("task_id"), "model_slug": slug, "chat_provider": PROVIDER_OF.get(slug or "")}


def with_call_history(parts: Mapping[str, Any], source: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """Saved-generation receipts decide billable acts; the whole turn retains all answered calls."""
    sub = (source or {}).get(SUBSCRIPTION_PART) or {}
    if not sub.get("calls"):
        return dict(parts)
    kept = dict(parts.get(SUBSCRIPTION_PART) or {})
    providers: list[str] = []
    for record in (kept, sub):
        for name in [*(record.get("providers") or []), *([record["provider"]] if record.get("provider") else [])]:
            if name not in providers:
                providers.append(name)
    kept["calls"] = dict(sub["calls"])
    if sub.get("call_providers"):
        kept["call_providers"] = dict(sub["call_providers"])
    # The current turn's actual message payment wins over an earlier save's snapshot.
    if sub.get("chat"):
        kept["chat"] = sub["chat"]
    else:
        kept.pop("chat", None)
    kept.pop("provider", None)
    kept.pop("providers", None)
    if len(providers) == 1:
        kept["provider"] = providers[0]
    elif providers:
        kept["providers"] = providers
    return {**parts, SUBSCRIPTION_PART: kept}

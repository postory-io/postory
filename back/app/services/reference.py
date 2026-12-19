"""Reference data service with 24-hour caching."""

from cachetools import TTLCache
from sqlalchemy.orm import Session

from app.models import AIModel, Language, Mode, SocialMediaPlatform
from app.services.post_formats import POST_FORMATS

# Cache with 24-hour TTL, max 1 item (all data cached together)
_cache: TTLCache = TTLCache(maxsize=1, ttl=86400)  # 86400 seconds = 24 hours
CACHE_KEY = "all_references"


def get_all_references(db: Session) -> dict:
    """
    Fetch all reference data with 24-hour caching.

    Returns cached data if available, otherwise queries database
    and caches the result. A local run on a subscription lists its models after the DB's
    (``services/llm/local_ai``), on a copy: the cache holds the DB's alone.
    """
    from app.services.llm import local_ai

    virtual = local_ai.virtual_rows()
    data = _cached_references(db)
    return {**data, "ai_models": [*data["ai_models"], *virtual]} if virtual else data


def _cached_references(db: Session) -> dict:
    if CACHE_KEY in _cache:
        return _cache[CACHE_KEY]

    # Query all tables ordered by 'order' field
    ai_models = db.query(AIModel).order_by(AIModel.order).all()
    modes = db.query(Mode).order_by(Mode.order).all()
    social_media_platforms = db.query(SocialMediaPlatform).order_by(SocialMediaPlatform.order).all()
    languages = db.query(Language).order_by(Language.order).all()

    result = {
        "ai_models": [
            {"id": m.id, "name": m.name, "slug": m.slug, "description": m.description, "version": m.version, "is_disabled": m.is_disabled, "provider": m.provider, "api_name": m.api_name, "order": m.order}
            for m in ai_models
        ],
        "modes": [
            {"id": m.id, "name": m.name, "slug": m.slug, "description": m.description, "order": m.order, "admin_only": m.admin_only}
            for m in modes
        ],
        "post_types": [
            # The post format cards (the post_types table is dropped).
            {"id": card.id, "name": card.name, "slug": card.slug, "description": card.description, "order": order}
            for order, card in enumerate(POST_FORMATS, 1)
        ],
        "social_media_platforms": [
            {"id": s.id, "name": s.name, "slug": s.slug, "description": s.description, "order": s.order}
            for s in social_media_platforms
        ],
        "translations": [
            {"id": lang.id, "name": lang.name, "slug": lang.slug, "order": lang.order}
            for lang in languages
        ],
    }

    _cache[CACHE_KEY] = result
    return result


def references_with_default(db: Session) -> dict:
    """The references and the chat's ``default_model_slug``, read live on each call
    (the keys' availability moves within minutes) — never cached. On a local run
    on a subscription, its enabled ``model_sections`` too. The default stays on the API."""
    from app.services.llm import local_ai
    from app.services.llm.chat_default import default_chat_model_slug

    data = get_all_references(db)
    if gone := local_ai.gone_rows():  # an Ollama model its server no longer has: off on its own row
        data = {**data, "ai_models": [{**m, "is_disabled": True} if m["slug"] in gone else m for m in data["ai_models"]]}
    enabled = [
        m["slug"] for m in data["ai_models"]
        if not m["is_disabled"] and m["provider"] and m["api_name"] and m["provider"] != local_ai.ROW_PROVIDER
    ]
    out = {**data, "default_model_slug": default_chat_model_slug(enabled)}
    if local_ai.enabled():
        out["model_sections"] = local_ai.sections()
    return out


def invalidate_cache() -> None:
    """Invalidate the reference data cache."""
    _cache.pop(CACHE_KEY, None)

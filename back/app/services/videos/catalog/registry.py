"""The video registry: every card by id, and the one lookup of each. A new model is a new card module and
one line in :data:`GENERATORS`; a model taken off the list moves to :data:`RETIRED`, so its old rows keep their
name while a new request naming it is refused with its replacement (``model_retired``) — never made on another model
silently, at a price nobody was shown (Codex)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Optional

from app.services.videos.catalog import (
    changers, grok_imagine_lite, grok_subscription, happywan, seedance_2_6, seedance_2_6_flash, upscalers,
)
from app.services.videos.catalog.base import Changer, Upscaler, VideoModel

#: The models on OpenRouter's video API, paid in credits, in the order the dialog lists them.
GENERATORS: dict[str, VideoModel] = {
    c.id: c for c in (seedance_2_6.CARD, seedance_2_6_flash.CARD, happywan.CARD, grok_imagine_lite.CARD)
}
#: Every model a local run makes on the user's own subscription, by id.
SUBSCRIPTION_MODELS: dict[str, VideoModel] = {c.id: c for c in (grok_subscription.CARD,)}
#: The upscalers and changers, by the key a caller names them by, in the dialog's order.
UPSCALERS: dict[str, Upscaler] = {u.key: u for u in (upscalers.BYTEDANCE_STANDARD, upscalers.FLUX)}
CHANGERS: dict[str, Changer] = {c.key: c for c in (changers.FLUX, changers.KLING)}

#: What a clip is made with when nobody picked (a UGC video's model too).
DEFAULT_MODEL = happywan.CARD.id
#: The upscaler a caller naming none gets: the cheapest.
DEFAULT_UPSCALER = upscalers.BYTEDANCE_STANDARD.key
#: Words alone go to it; a photo needs a changer that takes one (:func:`changer_for`).
DEFAULT_CHANGER = changers.FLUX.key

#: A model or tool taken off the list: its id (or an upscaler's key) → ``(its name, what stands in for it)``. Its old
#: rows keep the name; a request naming it is refused ``model_retired`` naming the replacement (``registry.retired``).
RETIRED: dict[str, tuple[str, str]] = {
    "google/veo-3.1-fast": ("Veo 3.1 Fast", grok_imagine_lite.CARD.id),
    "google/veo-3.1-lite": ("Veo 3.1 Lite", grok_imagine_lite.CARD.id),
    "bytedance/seedance-2.0-fast": ("Seedance 2.0 Fast", happywan.CARD.id),
    "bytedance/seedance-2.5-flash": ("Seedance 2.5 Flash", happywan.CARD.id),
    "bytedance/seedance-2.5": ("Seedance 2.5", seedance_2_6.CARD.id),
    "bytedance/seedance-2.5-draft": ("Seedance 2.5 Draft", seedance_2_6_flash.CARD.id),
    "fal-ai/bytedance-upscaler/pro": ("ByteDance Pro", upscalers.FLUX.id),
    "bytedance_pro": ("ByteDance Pro", upscalers.FLUX.key),
}
#: The chat names of a retired model (``VideoAction.model``), each to its retired id.
RETIRED_CHAT_KEYS: dict[str, str] = {
    "veo-3.1-fast": "google/veo-3.1-fast", "veo-fast": "google/veo-3.1-fast", "veo-3.1-lite": "google/veo-3.1-lite",
    "veo": "google/veo-3.1-lite", "seedance-2.0-fast": "bytedance/seedance-2.0-fast",
    "seedance-2.5-flash": "bytedance/seedance-2.5-flash", "seedance-2.5": "bytedance/seedance-2.5",
    "seedance-2.5-draft": "bytedance/seedance-2.5-draft",
}


def _check() -> None:
    """The lineup as a whole: one model for real people, the default listed, every subscription model of the
    contract carded and within the bridge's bounds, every name unique."""
    from app.services.llm.local_ai_contracts import SUBSCRIPTION_VIDEO_MODELS as contract

    problems = []
    people = [m.id for m in GENERATORS.values() if "people" in m.roles]
    if len(people) != 1:
        problems.append(f"exactly one model has the people role, found {people}")
    for role in ("avatar", "ugc", "copy"):
        if sum(role in m.roles for m in GENERATORS.values()) != 1:
            problems.append(f"exactly one model has the {role} role")
    if DEFAULT_MODEL not in GENERATORS:
        problems.append("the default model is listed")
    keys = [m.chat_key for m in (*GENERATORS.values(), *SUBSCRIPTION_MODELS.values())]
    names = [*keys, *(a for m in GENERATORS.values() for a in m.aliases), *RETIRED_CHAT_KEYS]
    if len(names) != len(set(names)):
        problems.append("a chat name used twice")
    if set(contract) != set(SUBSCRIPTION_MODELS):
        problems.append(f"subscription cards {sorted(SUBSCRIPTION_MODELS)} != the contract's {sorted(contract)}")
    for m in SUBSCRIPTION_MODELS.values():
        free = all(m.pricing.usd(resolution=r, aspect=a, seconds=d, sound=s, photos=p) == 0
                   for r in m.resolutions for a in m.aspects for d in m.durations for s in m.sound_options
                   for p in range(3))
        images = max(len(m.frames), m.max_reference_photos)
        if contract.get(m.id) != m.subscription or not free \
                or not 0 < m.timeout_s <= grok_subscription.MAX_TIMEOUT_S or images > grok_subscription.MAX_IMAGES:
            problems.append(f"{m.id}: a subscription card is its contract provider's, free, with a bridge deadline of "
                            f"1-{grok_subscription.MAX_TIMEOUT_S} s and at most {grok_subscription.MAX_IMAGES} images")
    for m in GENERATORS.values():
        if m.subscription is not None:
            problems.append(f"{m.id}: an API card names no subscription")
    live = {*GENERATORS, *SUBSCRIPTION_MODELS, *(u.id for u in UPSCALERS.values()), *UPSCALERS,
            *(c.id for c in CHANGERS.values())}
    if set(RETIRED) & live or any(stand not in live for _name, stand in RETIRED.values()):
        problems.append("a retired id is live, or stands in for one that is not")
    if problems:
        raise RuntimeError("video registry: " + "; ".join(problems))


_check()


class _Catalogue(Mapping):
    """:data:`GENERATORS`, plus each of :data:`SUBSCRIPTION_MODELS` whose provider this user enabled
    (``local_ai_access.allowed_providers``). Off — production — it is exactly the API models."""

    @staticmethod
    def _rows() -> dict[str, VideoModel]:
        from app.services.llm.local_ai_access import allowed_providers

        allowed = allowed_providers()
        if not allowed:
            return GENERATORS
        return {**GENERATORS, **{mid: m for mid, m in SUBSCRIPTION_MODELS.items() if m.subscription in allowed}}

    def __getitem__(self, key: str) -> VideoModel:
        return self._rows()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._rows())

    def __len__(self) -> int:
        return len(self._rows())


#: Every model a user can pick now: the API models, and each subscription model its provider enabled.
VIDEO_MODELS: Mapping[str, VideoModel] = _Catalogue()

UPSCALER_BY_MODEL: dict[str, Upscaler] = {u.id: u for u in UPSCALERS.values()}
CHANGER_BY_MODEL: dict[str, Changer] = {c.id: c for c in CHANGERS.values()}


def get_model(model_id: Optional[str]) -> Optional[VideoModel]:
    """The model by its id among those this user can pick now; None for an unknown or retired one
    (:func:`retired` says which). A subscription model whose provider is off is None here."""
    return VIDEO_MODELS.get(model_id) if model_id else None


def known_model(model_id: Optional[str]) -> Optional[VideoModel]:
    """The model a stored generation names, whatever is enabled now; a retired one's stand-in (for history and
    recovery reads — its length, its sizes — never for a new request)."""
    if not model_id:
        return None
    if model_id in RETIRED:
        model_id = RETIRED[model_id][1]
    return GENERATORS.get(model_id) or SUBSCRIPTION_MODELS.get(model_id)


def retired(model_id: Optional[str]) -> Optional[tuple[str, str]]:
    """``(its name, the id that replaces it)`` of a retired model or tool; None for any other."""
    return RETIRED.get(model_id or "")


def by_chat_key(name: str) -> Optional[str]:
    """The id a chat's name for a model means (its ``chat_key`` or an alias; a retired model's old id), or None."""
    name = (name or "").strip().lower()
    for m in (*GENERATORS.values(), *SUBSCRIPTION_MODELS.values()):
        if name == m.chat_key or name in m.aliases or name == m.id:
            return m.id
    return RETIRED_CHAT_KEYS.get(name) or (name if name in RETIRED else None)


def chat_keys() -> dict[str, str]:
    """Every API model's chat name → its id, in the list's order (the ``video`` action's names)."""
    return {m.chat_key: m.id for m in GENERATORS.values()}


def model_for(role: str) -> VideoModel:
    """The API model with ``role`` (:data:`catalog.base.ROLES`): ``people`` is the one a real-person refusal offers."""
    found = next((m for m in GENERATORS.values() if role in m.roles), None)
    if found is None:
        raise LookupError(f"no video model has the {role} role")
    return found


def _cheapest_first(models) -> list[VideoModel]:
    """By the price of a default 9:16 clip, cheapest first (a refusal offers the cheapest that takes it)."""
    def price(m: VideoModel):
        return m.pricing.usd(resolution=m.default_resolution, aspect="9:16" if "9:16" in m.aspects else m.aspects[0],
                             seconds=m.default_duration, sound=True, photos=0)

    return sorted(models, key=price)


def models_taking(capability: str, among=None) -> list[VideoModel]:
    """The models this user can pick now (or ``among``) that take ``capability`` — ``reference_video``,
    ``reference_photos``, ``reference_audio``, ``people``, ``end_frame``, ``continue`` — cheapest first."""
    test = {
        "reference_video": lambda m: m.takes_reference_video,
        "reference_photos": lambda m: m.takes_reference_photos,
        "reference_audio": lambda m: m.takes_reference_audio,
        "people": lambda m: m.people_ok,
        "end_frame": lambda m: "last_frame" in m.frames,
        "continue": lambda m: m.continues_by is not None,
    }[capability]
    return _cheapest_first([m for m in (VIDEO_MODELS.values() if among is None else among) if test(m)])


def model_to_offer(capability: str, resolution: Optional[str] = None) -> Optional[VideoModel]:
    """The model a refusal names for ``capability``: the cheapest that takes it, one that makes the asked
    ``resolution`` first."""
    found = models_taking(capability)
    ranked = sorted(found, key=lambda m: bool(resolution) and resolution not in m.resolutions)
    return ranked[0] if ranked else None


def upscaler_of(model_id: Optional[str]) -> Optional[Upscaler]:
    """The upscaler a row's ``model`` names (a retired one's stand-in, for its old rows); None for any other row."""
    found = UPSCALER_BY_MODEL.get(model_id or "")
    if found is None and model_id in RETIRED:
        found = UPSCALER_BY_MODEL.get(RETIRED[model_id][1])
    return found


def changer_of(model_id: Optional[str]) -> Optional[Changer]:
    """The changer a row's ``model`` names; None for any other row."""
    return CHANGER_BY_MODEL.get(model_id or "")


def changer_for(photos: int) -> Changer:
    """The changer a change with ``photos`` reference photos goes to when none is named: words alone the default,
    photos the first that takes them."""
    if not photos:
        return CHANGERS[DEFAULT_CHANGER]
    return next(c for c in CHANGERS.values() if c.max_photos)


def model_label(model_id: Optional[str]) -> Optional[str]:
    """The name a generation made with ``model_id`` shows: a retired model's own, else its card's; None unknown."""
    if model_id in RETIRED:
        return RETIRED[model_id][0]
    tool = upscaler_of(model_id) or changer_of(model_id)
    if tool is not None:
        return tool.label
    model = known_model(model_id)
    return model.label if model is not None else None

"""The MCP surface's one view of the networks: every network fact
the tools, their descriptions, the instructions and the cards use comes from
the network registry (``services/networks``) through here, read at call time.

A new network is its registry entry plus one icon in the card kit
(``widgets/templates/_kit.js`` GLYPHS, its ``.pk-net-<id>`` tile in
``_base.css`` and a brand colour in ``widgets/build.py`` when the tile uses
one); nothing else in ``app/mcp`` names it.
``tests/unit/mcp/test_network_agnostic.py`` fails on a network list or map
written anywhere else.

Two sets matter here:

* **publish networks** — what accounts, drafts, publishing and the calendar
  reach: the registry's non-paused providers (``registry.publish_platforms``),
  a network in preview only in a call by an admin or app reviewer
  (``registry.acting_user``) — so a description, a prompt or a
  module constant, read outside any call, names the public networks alone;
* **archive networks** — what Postory imports and reads back (posts, replies,
  stats, the voice): the registry's ``archive`` capability; the received
  replies and ``answer_replies`` its ``replies``. A network
  joins them by its entry and a reader in the services, never by an MCP change.

Tool docstrings carry ``{publish_networks}``, ``{archive_networks}`` and
``{media_rules}``; ``registry.mcp_tool`` fills them (``fill``) when the tool
registers, so the description a client lists names today's networks.
"""

from __future__ import annotations

import re
from functools import lru_cache
from collections.abc import Sequence
from typing import Any, Iterable, Optional

from app.services.networks import registry


def providers() -> list:
    """Every registered provider, paused or not, in the registry's order."""
    return sorted(registry.PROVIDERS.values(), key=lambda p: (p.order, p.platform))


def provider(platform: Optional[str]):
    """The provider of ``platform`` (or one of its aliases), else None."""
    name = canonical(platform)
    return registry.PROVIDERS.get(name) if name else None


def canonical(platform: Any) -> Optional[str]:
    """``platform``'s registry id: itself, or the network an alias names."""
    if not isinstance(platform, str) or not platform:
        return None
    value = platform.strip().lower()
    if value in registry.PROVIDERS:
        return value
    return next((p.platform for p in registry.PROVIDERS.values() if value in p.aliases), value)


def publish_platforms() -> tuple[str, ...]:
    """The networks a post may target now (paused ones left out), for whom this
    call acts (``registry.acting_user``): a network in preview for an admin or
    app reviewer only; outside a call, the public ones."""
    live = set(registry.publish_platforms(registry.acting_user()))
    return tuple(p.platform for p in providers() if p.platform in live)


class CapablePlatforms(tuple):
    """The networks that have one capability, and its name (``capability``):
    a call scoped to them refuses an account of another network with that
    capability's refusal (``accounts._one_of``, the registry's gate)."""

    capability: str


def capable_platforms(capability: str) -> CapablePlatforms:
    """``registry.platforms_with(capability)``, knowing which capability — a
    network in preview only for whom this call acts (``publish_platforms``)."""
    user = registry.acting_user()
    out = CapablePlatforms(
        p for p in registry.platforms_with(capability) if registry.network_available(user, p)
    )
    out.capability = capability
    return out


class ActingPlatforms(Sequence):
    """``capable_platforms(capability)``, read anew on every use: a module
    constant that follows whom each call acts for (``registry.acting_user``).

    ``accounts.ARCHIVE_PLATFORMS`` / ``RECEIVED_PLATFORMS`` are imported by
    name across ``app/mcp``; computed once at import they named the public
    networks only, so an admin's AI app never reached a preview network's
    refresh or replies. Iterating, ``in``, ``len`` and
    ``tuple()`` all read the call's own set; ``capability`` names the refusal
    (``accounts._one_of``).
    """

    def __init__(self, capability: str) -> None:
        self.capability = capability

    def _now(self) -> CapablePlatforms:
        return capable_platforms(self.capability)

    def __getitem__(self, index):
        return self._now()[index]

    def __len__(self) -> int:
        return len(self._now())

    def __iter__(self):
        return iter(self._now())

    def __contains__(self, platform) -> bool:
        return platform in self._now()

    def __repr__(self) -> str:
        return f"ActingPlatforms({self.capability!r}: {tuple(self._now())!r})"


def archive_platforms() -> CapablePlatforms:
    """The networks Postory imports and reads back: the registry's
    ``archive`` capability."""
    return capable_platforms("archive")


def reply_platforms() -> CapablePlatforms:
    """The networks whose received replies Postory reads and answers
    (``answer_replies``, the received-replies tools): the registry's
    ``replies`` capability. LinkedIn takes none."""
    return capable_platforms("replies")


def card_platforms() -> tuple[str, ...]:
    """Every network a card may draw a tile for: the registry's, those in
    preview too (Studio writes for them, ``catalog.WRITING_ONLY_LIMITS``)."""
    return tuple(p.platform for p in providers() if p.preview_writing or registry.network_available(registry.acting_user(), p.platform))


def name(platform: Optional[str]) -> str:
    """The network's name in a sentence; an unknown id title-cased."""
    found = provider(platform)
    if found is not None:
        return found.network_name
    return (platform or "").replace("_", " ").title()


def names(platforms: Iterable[str], conj: str = "or") -> str:
    """``"X, Threads, Bluesky or LinkedIn"``."""
    words = [name(p) for p in platforms]
    if not words:
        return ""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {conj} {words[-1]}"


def who(platform: Optional[str], handle: Optional[str]) -> Optional[str]:
    """``"@handle"`` — or the bare name where the network's handle is one."""
    bare = (handle or "").strip().lstrip("@")
    if not bare:
        return None
    found = provider(platform)
    prefix = found.handle_prefix if found is not None else "@"
    return f"{prefix}{bare}"


@lru_cache(maxsize=64)
def _pattern(source: str) -> re.Pattern:
    return re.compile(source)


#: The first network's rule holds a handle whose network is unknown (an
#: answer that names none is an X-era body); a name is capped here.
NAME_CAP = 100


def display_handle(platform: Optional[str], value: Any) -> Optional[str]:
    """A display-only handle (``@`` stripped), valid for its network, else None.

    A network with a ``handle_pattern`` keeps only a handle matching it whole
    (lower-cased where its handles are domains); one without keeps any plain
    text up to ``NAME_CAP`` (a member's name). With no known network, the
    rule of the first network that has one. Written with ``textContent``;
    never a link or a tool argument.
    """
    if not isinstance(value, str):
        return None
    handle = value.strip().removeprefix("@")
    if not handle or any(ord(c) < 32 for c in handle):
        return None
    found = provider(platform) or next((p for p in providers() if p.handle_pattern), None)
    if found is None or not found.handle_pattern:
        return handle[:NAME_CAP]
    if not _pattern(found.handle_pattern).fullmatch(handle):
        return None
    return handle.lower() if found.handle_lowercase else handle


def hosts(platform: Optional[str]) -> frozenset[str]:
    found = provider(platform)
    return found.web_hosts if found is not None else frozenset()


def post_hosts() -> frozenset[str]:
    """Every network's post-page hosts (``_bridge.js`` POST_HOSTS)."""
    return frozenset().union(*(p.web_hosts for p in providers()))


def platform_of_host(host: Optional[str]) -> Optional[str]:
    host = (host or "").lower()
    return next((p.platform for p in providers() if host in p.web_hosts), None)


def has_views(platform: Optional[str]) -> bool:
    found = provider(platform)
    return found.post_views if found is not None else True


def media_origins() -> list[str]:
    """Every network's media CDN origins, in order, once each."""
    out: list[str] = []
    for p in providers():
        out += [o for o in p.media_origins if o not in out]
    return out


def counting_unit(platform: Optional[str]) -> str:
    found = provider(platform)
    return found.text.unit if found is not None else "characters"


def can_thread(platform: Optional[str]) -> bool:
    found = provider(platform)
    return found is not None and found.thread_mode != "none"


def supports(platform: Optional[str], capability: str) -> bool:
    """Whether the network has ``capability`` (its registry entry's
    platform-wide state is ``available``; an account may still need a
    reconnect for it)."""
    found = provider(platform)
    return found is not None and getattr(found.capabilities, capability, "unsupported") == "available"


def networks_with(capability: str) -> tuple[str, ...]:
    """The publish networks that have ``capability`` (``supports``)."""
    return tuple(p for p in publish_platforms() if supports(p, capability))


def post_types(platform: Optional[str]) -> tuple[str, ...]:
    """The kinds of post an account of ``platform`` chooses from (``post_type``
    on the draft tools): its provider's ``post_types`` ids where the network
    has the setting and 2+ kinds (``catalog.delivery_post_type``'s rule), else ()."""
    found = provider(platform)
    if found is None or "post_type" not in found.setting_keys():
        return ()
    kinds = tuple(t.id for t in found.post_types())
    return kinds if len(kinds) > 1 else ()


def post_type_ids() -> list[str]:
    """Every kind ``post_type`` may name, over all registered networks (the schema's enum)."""
    return list(dict.fromkeys(k for p in providers() for k in post_types(p.platform)))


def post_type_platforms(value: Optional[str] = None) -> tuple[str, ...]:
    """The publish networks with a ``post_type`` choice (that offer ``value``, when named)."""
    return tuple(
        p for p in publish_platforms() if post_types(p) and (value is None or value in post_types(p))
    )


def post_type_line() -> str:
    """Each publish network with a ``post_type`` choice and its kinds, e.g.
    "Instagram (post, carousel, reel, story)"; "" when none."""
    words = [f"{name(p)} ({', '.join(post_types(p))})" for p in post_type_platforms()]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} or {words[-1]}" if words else ""


def required_settings() -> str:
    """Each publish network's post settings with no default that always show
    (``x-postory-no-default``, no ``x-postory-requires``), e.g. "; YouTube must
    set title, privacy_status, made_for_kids"; "" when none (``network_settings``)."""
    from app.services.networks.settings_models import NO_DEFAULT

    words = []
    for p in publish_platforms():
        found = provider(p)
        props = (found.settings_schema().get("properties") or {}) if found is not None else {}
        must = [k for k, v in props.items() if v.get(NO_DEFAULT) and not v.get("x-postory-requires")]
        if must:
            words.append(f"{name(p)} must set {', '.join(must)}")
    return "".join(f"; {w}" for w in words)


def media_line(platform: Optional[str]) -> str:
    """One sentence of what one part may carry, from the network's media rules."""
    found = provider(platform)
    if found is None:
        return ""
    m = found.media
    unit = "part" if found.thread_mode != "none" else "post"
    kinds = []
    if m.max_images:
        kinds.append(f"{m.max_images} image{'s' if m.max_images > 1 else ''}")
    if m.max_gifs:
        kinds.append(f"{m.max_gifs} GIF{'s' if m.max_gifs > 1 else ''}")
    if m.max_videos:
        kinds.append(f"{m.max_videos} video{'s' if m.max_videos > 1 else ''}")
    if not kinds:
        return f"{found.network_name}: text only."
    lead = "up to " if max(m.max_images, m.max_gifs, m.max_videos) > 1 else ""
    joined = kinds[0] if len(kinds) == 1 else f"{', '.join(kinds[:-1])} or {kinds[-1]}"
    return f"{found.network_name}: {lead}{joined} per {unit}."


def media_summary(platform: Optional[str], max_items: int | None = None) -> str:
    """What one part may carry, with sizes, from the network's media rules
    (``list_accounts`` ``limits.media``): "per part up to 20 images, or 1 GIF,
    or 1 video up to 512 MB; no link in part 1"."""
    from app.services.networks.base import GB, MB

    found = provider(platform)
    if found is None:
        return ""
    m = found.media_for_limit(max_items)
    limits = registry.attachment_limits(found, max_items)

    def size(n: Optional[int]) -> str:
        if not n:
            return ""
        return f" up to {n // GB} GB" if n >= GB and n % GB == 0 else f" up to {n // MB} MB"

    unit = "per part" if found.thread_mode != "none" else "per post"
    kinds_of_post = found.post_types()
    if kinds_of_post and m.max_videos == 1 and all(t.required_kind == "video" for t in kinds_of_post):
        items = "1 video" + (", with an optional cover image" if m.max_images else "")  # YouTube
    elif m.mix_images_and_video:
        items = f"1-{m.max_items_per_part} items" + (" (2+ is a carousel)" if m.max_items_per_part > 1 else "")
    else:
        kinds = []
        if m.max_images:
            kinds.append(f"{m.max_images} image{'s' if m.max_images > 1 else ''}")
        if m.max_gifs:
            kinds.append(f"{m.max_gifs} GIF{'s' if m.max_gifs > 1 else ''}")
        if m.max_videos:
            kinds.append(f"{m.max_videos} video{'s' if m.max_videos > 1 else ''}")
        if not kinds:
            return f"{unit}: text only"
        lead = "up to " if max(m.max_images, m.max_gifs, m.max_videos) > 1 else ""
        items = lead + (kinds[0] if len(kinds) == 1 else ", or ".join(kinds)) + (", not mixed" if len(kinds) > 1 else "")
    details = []
    if m.image_mimes:
        mimes = sorted(x.split("/")[1].upper() for x in m.image_mimes)
        details.append("images " + ", ".join(mimes[:-1]) + (" or " if len(mimes) > 1 else "") + mimes[-1]
                       + size(limits["max_image_bytes"]))
    elif limits["max_image_bytes"]:
        details.append("images" + size(limits["max_image_bytes"]))
    if m.max_gifs and limits["max_gif_bytes"]:
        details.append("GIFs" + size(limits["max_gif_bytes"]))
    if limits["max_video_bytes"] and m.max_videos:
        details.append("videos" + size(limits["max_video_bytes"]))
    out = f"{unit} {items}" + ("; " + ", ".join(details) if details else "")
    if m.max_audios:  # Audio goes alone, where the network takes it
        out += f"; or {m.max_audios} audio file alone{audio_formats(m.audio_mimes)}{size(limits['max_audio_bytes'])}"
    if not found.link_in_first_part:
        out += "; no link in part 1"
    return out


def audio_formats(mimes) -> str:
    """" (MP3 or M4A)" for a network that takes only some audio types; "" for every type."""
    if mimes is None:
        return ""
    from app.services.publish_media_networks import _AUDIO_FORMAT_NAMES, _either

    return f" ({_either([name for name, types in _AUDIO_FORMAT_NAMES if types & set(mimes)])})"


def media_rules(platforms: Optional[Iterable[str]] = None) -> str:
    """Each publish network's media rule line (its provider's own words)."""
    lines = []
    for p in platforms if platforms is not None else publish_platforms():
        found = provider(p)
        if found is None:
            continue
        try:
            lines.append(found.media_rule_line())
        except NotImplementedError:
            lines.append(media_line(p))
    return " ".join(lines)


def kit_data() -> dict:
    """What the card kit knows of each network (``_kit.js`` NETWORKS), keyed
    by id in the registry's order: its name, handle rule, hosts, aliases and
    whether it shows views. Written into the kit when a card is built."""
    out: dict = {}
    for p in providers():
        out[p.platform] = {
            "name": p.network_name,
            "prefix": p.handle_prefix,
            "handle": p.handle_pattern,
            "lower": p.handle_lowercase,
            "hosts": sorted(p.web_hosts),
            "aliases": list(p.aliases),
            "views": p.post_views,
        }
    return out


#: A bare platform argument's suffix for a network's paid long-post tier
#: (``x_premium``): the network's ``premium_limit``.
PREMIUM_SUFFIX = "_premium"


def platform_choices() -> tuple[str, ...]:
    """What a bare ``platform`` argument takes: each publish network, and
    ``<id>_premium`` after one with a paid long-post tier."""
    out: list[str] = []
    for platform in publish_platforms():
        out.append(platform)
        if provider(platform).text.premium_limit is not None:
            out.append(platform + PREMIUM_SUFFIX)
    return tuple(out)


def split_premium(value: Optional[str]) -> tuple[Optional[str], bool]:
    """``("x", True)`` for ``x_premium``; ``(value, False)`` otherwise."""
    if value and value.endswith(PREMIUM_SUFFIX):
        base = value[: -len(PREMIUM_SUFFIX)]
        found = provider(base)
        if found is not None and found.text.premium_limit is not None:
            return base, True
    return value, False


def free_platforms() -> tuple[str, ...]:
    """The archive networks whose reads cost no credits (``classify``)."""
    from app.services.x_data.classify import is_free_platform

    return tuple(p for p in archive_platforms() if is_free_platform(p))


def unread_platforms() -> tuple[str, ...]:
    """The publish networks Postory reads nothing back from (no archive)."""
    archive = set(archive_platforms())
    return tuple(p for p in publish_platforms() if p not in archive)


def viewless_platforms() -> tuple[str, ...]:
    """The archive networks whose posts carry no view count."""
    return tuple(p for p in archive_platforms() if not has_views(p))


#: How a network's counting differs from plain characters, by its
#: ``TextRules.counting`` (``services/post_length`` counts each way).
COUNTING_NOTES = {
    "x_weighted": "weighs a link 23, an emoji or CJK 2",
    "graphemes": "counts graphemes",
    "mastodon_weighted": "counts graphemes, a link 23 and @user@server as @user",
    "utf16": "counts an emoji 2 or more and a styled (math-bold) letter 2",
}


def counting_notes() -> str:
    """``"X weighs a link 23, an emoji or CJK 2; Bluesky counts graphemes"``."""
    notes = [f"{p.network_name} {COUNTING_NOTES[p.text.counting]}"
             for p in providers() if p.platform in publish_platforms() and p.text.counting in COUNTING_NOTES]
    return "; ".join(notes) or "each network counts its own way"


def creator_confirmed_platforms() -> tuple[str, ...]:
    """The publish networks whose every delivery the account's owner confirms on
    Postory's preview page (``x-postory-creator-preview``, TikTok's rules)."""
    return tuple(p for p in publish_platforms() if (found := provider(p)) is not None and found.creator_preview_keys())


def _or_none(words: str, fallback: str = "none") -> str:
    return words or fallback


#: The tokens a tool docstring or title may carry (``fill``).
TOKENS = {
    "{publish_networks}": lambda: names(publish_platforms()),
    "{publish_ids}": lambda: ", ".join(publish_platforms()),
    "{archive_networks}": lambda: names(archive_platforms()),
    "{free_networks}": lambda: _or_none(names(free_platforms(), "and")),
    "{unread_networks}": lambda: _or_none(names(unread_platforms(), "and"), "no network"),
    "{viewless_networks}": lambda: _or_none(names(viewless_platforms(), "and"), "no network"),
    "{media_rules}": lambda: media_rules(),
    "{platform_choices}": lambda: ", ".join(platform_choices()),
    "{counting_notes}": counting_notes,
    "{post_types}": lambda: _or_none(post_type_line(), "no network yet"),
    "{required_settings}": required_settings,
    "{creator_confirmed}": lambda: _or_none(names(creator_confirmed_platforms(), "and"), "no network"),
}


#: ``{networks_with:<capability>}``: the publish networks that have it.
_WITH = re.compile(r"\{networks_with:(\w+)\}")


def fill(text: Optional[str]) -> Optional[str]:
    """``text`` with each network token replaced by today's registry words."""
    if not text:
        return text
    for token, value in TOKENS.items():
        if token in text:
            text = text.replace(token, value())
    return _WITH.sub(lambda m: _or_none(names(networks_with(m.group(1))), "no network"), text)


def doc(fn):
    """A decorator: ``fn``'s docstring with its network tokens filled (an
    ``/api/v1`` route's, read by FastAPI as its description)."""
    fn.__doc__ = fill(fn.__doc__)
    return fn


__all__ = [
    "archive_platforms", "doc", "can_thread", "canonical", "card_platforms", "counting_unit", "creator_confirmed_platforms",
    "display_handle", "fill", "free_platforms", "unread_platforms", "viewless_platforms", "platform_choices", "split_premium", "has_views", "hosts", "kit_data", "media_line", "media_origins",
    "media_rules", "media_summary", "name", "names", "platform_of_host", "post_hosts", "provider", "providers",
    "networks_with", "post_type_ids", "post_type_line", "post_type_platforms", "post_types", "publish_platforms", "reply_platforms", "required_settings", "supports", "who",
]

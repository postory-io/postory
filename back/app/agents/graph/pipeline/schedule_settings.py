"""What the SCHEDULE planner knows of network settings, and the async halves of ``set_settings``.

Every fact comes from the provider contract (``NetworkProvider.settings_schema()``, ``settings_models.py``):
a field's type, allowed values, limits, default, ``x-postory-requires`` and
``x-postory-no-default``.

* :func:`settings_block` — the planner's NETWORK SETTINGS lines, one per network of the user's accounts (any of
  them may be named; a post goes to some of them), in a fixed order so the block is the same turn after turn;
  each account on a board post whose network has a choice of the account's own (a Pinterest board, a Discord
  channel: :func:`choice_key`) lists them (``NetworkProvider.account_choices``, read only then).
* :func:`fill_generated` — a value the user asked the agent to WRITE (``generate=true``: a title, tags, a Threads
  topic) is written by the fast model and fitted to the network (``network_titles.fit_title`` / ``fit_tags``)
  before the ops run; what the planner put in ``value`` is never used for it.
* :func:`ask_replan` / :func:`settings_retry` — a value the network's model refused (``settings_invalid``) or a
  key its schema lacks (``unknown_setting``): the apply node routes back once, the planner reads the field errors
  (:func:`replan_line`), and only its corrected ``set_settings`` ops run; what it still cannot fix keeps its
  refusal, whose line names the field and its allowed values.

Which settings are the user's own declaration (D6) and which a model may write are policy, held here:
:data:`DECLARATIONS` and :func:`generatable`.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Iterable, Mapping, Optional

from app.agents.shared.networks import canonical_platform

logger = logging.getLogger(__name__)

REQUIRES = "x-postory-requires"
WIDGET = "x-postory-widget"
#: Settings only the user may declare: set only from their own words this turn. An account's
#: own choice (a Pinterest board, a Discord channel) is one too when it has more than one (``schedule_settings_ops``).
DECLARATIONS = {"youtube": {"privacy_status", "made_for_kids", "has_paid_product_placement"},
                "instagram": {"collaborators"},
                "tiktok": {"privacy_level", "allow_comment", "allow_duet", "allow_stitch",
                           "brand_organic_toggle", "brand_content_toggle"}}
#: Widgets whose value belongs to one account (an X community is membership per account, a Pinterest board and a
#: Discord channel are the account's): a network named alone with several accounts asks which.
ACCOUNT_BOUND_WIDGETS = ("community_id", "account_choice")
#: ``{connection id: [{"value", "label"}]}`` of the accounts whose choices were read this turn.
ACCOUNT_CHOICES_KEY = "_turn_account_choices"
#: A list of choices longer than this is cut in the planner's block (the op still checks every one).
CHOICES_LISTED = 30
GENERATE_MODEL = "claude-haiku-5-5"
GENERATE_TIMEOUT_S = 15.0
TOPIC_MAX = 50
#: Field names said in a reply (the schema's own title otherwise).
_LABELS = {"is_ghost": "ghost post", "topic_tag": "topic", "community_id": "community", "reply_settings": "who can "
           "reply", "reply_control": "who can reply", "reply_gate": "who can reply", "reply_allow": "who may reply",
           "share_with_followers": "share with followers", "board_id": "board",
           "channel_id": "Discord channel", "privacy_status": "privacy",
           "made_for_kids": "made for kids", "has_paid_product_placement": "paid product placement",
           "category_id": "category", "notify_subscribers": "notify subscribers", "allow_quotes": "quotes",
           "thumbnail_media_id": "cover", "post_mode": "way of posting", "privacy_level": "audience",
           "allow_comment": "comments", "allow_duet": "Duet", "allow_stitch": "Stitch",
           "brand_organic_toggle": "\"your brand\" disclosure", "brand_content_toggle": "\"branded content\" disclosure",
           "is_aigc": "AI-generated label", "photo_title": "photo title", "photo_cover_index": "cover photo",
           "video_cover_timestamp_ms": "cover frame"}


#: The card's own words for each field and option (``front/src/components/post/networkSettingsMessages.ts``,
#: ``locales/en.json``), so a reply names a stored value as the settings strip shows it — never the user's words
#: ("followers can reply" over a card reading "Accounts you follow"). Keyed ``<platform>.<field>``;
#: ``test_settings_ops`` holds every enum value of every network's schema to a word here.
_CARD_WORDS: dict[str, tuple[str, dict[str, str]]] = {
    "x.community_id": ("Community", {}),
    "x.share_with_followers": ("Share with followers", {}),
    "x.reply_settings": ("Who can reply", {
        "everyone": "Everyone", "following": "Accounts you follow", "mentionedUsers": "Only accounts you mention",
        "subscribers": "Your subscribers", "verified": "Verified accounts"}),
    "threads.topic_tag": ("Topic", {}),
    "threads.is_ghost": ("Ghost post", {}),
    "threads.reply_control": ("Who can reply", {
        "everyone": "Everyone", "accounts_you_follow": "Accounts you follow",
        "mentioned_only": "Only accounts you mention", "parent_post_author_only": "Only you",
        "followers_only": "Your followers"}),
    "bluesky.reply_gate": ("Who can reply", {"everyone": "Everyone", "nobody": "No one", "custom": "Selected groups"}),
    "bluesky.reply_allow": ("Allow replies from", {
        "mention": "Only accounts you mention", "follower": "Your followers", "following": "Accounts you follow"}),
    "bluesky.allow_quotes": ("Allow quote posts", {}),
    "instagram.post_type": ("Post type", {"post": "Post", "carousel": "Carousel", "reel": "Reel", "story": "Story"}),
    "instagram.collaborators": ("Collaborators", {}),
    "instagram.share_to_feed": ("Also show in feed", {}),
    "instagram.thumbnail_media_id": ("Cover", {}),
    "instagram.video_cover_timestamp_ms": ("Cover frame", {}),
    "instagram.trial_reel": ("Trial reel", {
        "off": "Off", "auto": "Share with followers if it performs well", "manual": "I'll share it in the Instagram app"}),
    "tiktok.post_type": ("Post type", {"video": "Video", "photo": "Photo post"}),
    "tiktok.post_mode": ("How to post", {
        "DIRECT_POST": "Post directly", "MEDIA_UPLOAD": "Send to TikTok inbox to finish editing"}),
    "tiktok.privacy_level": ("Who can view this post", {
        "PUBLIC_TO_EVERYONE": "Everyone", "MUTUAL_FOLLOW_FRIENDS": "Friends", "FOLLOWER_OF_CREATOR": "Followers",
        "SELF_ONLY": "Only me"}),
    "tiktok.allow_comment": ("Comment", {}),
    "tiktok.allow_duet": ("Duet", {}),
    "tiktok.allow_stitch": ("Stitch", {}),
    "tiktok.brand_organic_toggle": ("Your brand", {}),
    "tiktok.brand_content_toggle": ("Branded content", {}),
    "tiktok.is_aigc": ("AI-generated content", {}),
    "tiktok.photo_title": ("Title", {}),
    "tiktok.photo_cover_index": ("Cover", {}),
    "tiktok.video_cover_timestamp_ms": ("Cover", {}),
    "facebook.post_type": ("Post type", {"post": "Post", "reel": "Reel"}),
    "pinterest.board_id": ("Board", {}),
    "pinterest.title": ("Title", {}),
    "pinterest.link": ("Link", {}),
    "google_business.post_type": ("Post type", {"update": "Update", "event": "Event", "offer": "Offer"}),
    "google_business.call_to_action": ("Button", {
        "NONE": "None", "BOOK": "Book", "ORDER": "Order online", "SHOP": "Buy", "LEARN_MORE": "Learn more",
        "SIGN_UP": "Sign up", "CALL": "Call now"}),
    "google_business.call_to_action_url": ("Button link", {}),
    "google_business.event_title": ("Title", {}),
    "google_business.event_start": ("Starts", {}),
    "google_business.event_end": ("Ends", {}),
    "google_business.offer_coupon_code": ("Coupon code", {}),
    "google_business.offer_redeem_url": ("Redeem link", {}),
    "google_business.offer_terms": ("Terms", {}),
    "snapchat.post_type": ("Post type", {
        "spotlight": "Spotlight", "story": "Story", "saved_story": "Saved Story"}),
    "snapchat.title": ("Title", {}),
    "snapchat.link": ("Link", {}),
    "snapchat.story_duration": ("Story stays for", {
        "ONE_DAY": "1 day", "TWO_DAYS": "2 days", "THREE_DAYS": "3 days", "ONE_WEEK": "1 week"}),
    "snapchat.locale": ("Language", {
        "en_US": "English", "es_ES": "Spanish", "de_DE": "German", "fr_FR": "French", "it_IT": "Italian",
        "pt_BR": "Portuguese", "nl_NL": "Dutch", "pl_PL": "Polish", "cs_CZ": "Czech", "uk_UA": "Ukrainian",
        "ru_RU": "Russian", "tr_TR": "Turkish", "he_IL": "Hebrew", "ar_SA": "Arabic", "id_ID": "Indonesian",
        "vi_VN": "Vietnamese", "th_TH": "Thai", "zh_CN": "Chinese", "ja_JP": "Japanese", "ko_KR": "Korean"}),
    "mastodon.visibility": ("Visibility", {"public": "Public", "unlisted": "Quiet public", "private": "Followers only"}),
    "mastodon.spoiler_text": ("Content warning", {}),
    "telegram.silent": ("Send silently", {}),
    "telegram.disable_link_preview": ("No link preview", {}),
    "telegram.protect_content": ("Protect content", {}),
    "discord.channel_id": ("Channel", {}),
    "discord.silent": ("Send silently", {}),
    "discord.disable_link_preview": ("No link preview", {}),
    "youtube.title": ("Title", {}),
    "youtube.privacy_status": ("Visibility", {"public": "Public", "unlisted": "Unlisted", "private": "Private"}),
    "youtube.made_for_kids": ("Made for kids", {"true": "Yes", "false": "No"}),
    "youtube.has_paid_product_placement": ("Contains paid promotion", {}),
    "youtube.tags": ("Tags", {}),
    "youtube.category_id": ("Category", {
        "1": "Film & Animation", "2": "Autos & Vehicles", "10": "Music", "15": "Pets & Animals", "17": "Sports",
        "19": "Travel & Events", "20": "Gaming", "22": "People & Blogs", "23": "Comedy", "24": "Entertainment",
        "25": "News & Politics", "26": "Howto & Style", "27": "Education", "28": "Science & Technology",
        "29": "Nonprofits & Activism"}),
    "youtube.notify_subscribers": ("Notify subscribers", {}),
    "youtube.thumbnail_media_id": ("Cover", {}),
    "pinterest.thumbnail_media_id": ("Cover", {}),
    "pinterest.video_cover_timestamp_ms": ("Cover frame", {}),
    "facebook.thumbnail_media_id": ("Cover", {}),
    "linkedin.thumbnail_media_id": ("Cover", {}),
    "telegram.thumbnail_media_id": ("Cover", {}),
    "mastodon.thumbnail_media_id": ("Cover", {}),
}


def provider(platform: Any):
    from app.services.networks.registry import PROVIDERS

    return PROVIDERS.get(canonical_platform(platform) or "")


def field_specs(platform: Any) -> dict[str, dict]:
    """``{key: its JSON Schema}`` of the network's settings."""
    p = provider(platform)
    if p is None:
        return {}
    props = p.settings_schema().get("properties") or {}
    return {k: v for k, v in props.items() if isinstance(v, Mapping)}


def _plain_spec(spec: Mapping) -> dict:
    """The field's schema with an optional's (``anyOf`` with null) other option merged in."""
    out = {k: v for k, v in spec.items() if k != "anyOf"}
    for option in spec.get("anyOf") or []:
        if isinstance(option, Mapping) and option.get("type") != "null":
            out = {**option, **out}
    return out


def label(platform: Any, key: str) -> str:
    spec = field_specs(platform).get(key) or {}
    return _LABELS.get(key) or str(spec.get("title") or key.replace("_", " ")).lower()


def card_label(platform: Any, key: str) -> str:
    """The field's name as the card's settings strip shows it ("Who can reply")."""
    words = _CARD_WORDS.get(f"{canonical_platform(platform) or platform}.{key}")
    return words[0] if words else label(platform, key).capitalize()


def option_label(platform: Any, key: str, value: Any) -> Optional[str]:
    """An enum value as the card shows it ("following" → "Accounts you follow"); None for a value it has no word
    for."""
    words = _CARD_WORDS.get(f"{canonical_platform(platform) or platform}.{key}")
    raw = json.dumps(value) if isinstance(value, bool) else str(value)
    return (words[1].get(raw) if words else None)


def option_labels(platform: Any, key: str) -> list[str]:
    """Every option of an enum field as the card shows it; [] for a field that is no list."""
    words = _CARD_WORDS.get(f"{canonical_platform(platform) or platform}.{key}")
    return list(words[1].values()) if words else []


def value_label(platform: Any, key: str, value: Any) -> str:
    """A stored value as the card shows it: an option's label, On/Off, a list, a text in quotes; an empty value
    as the network's default. A text is the user's or the writer's words, code-quoted (``reply_language.quoted``):
    never translated with the line (a Threads topic "Social Media" read back as «…»)."""
    from app.agents.graph.reply_language import quoted

    if value in (None, "", []):
        default = (field_specs(platform).get(key) or {}).get("default")
        named = option_label(platform, key, default) if default not in (None, "", []) else None
        return f"default ({named})" if named else "none"
    if (named := option_label(platform, key, value)) is not None:
        return named
    if isinstance(value, bool):
        return "On" if value else "Off"
    if isinstance(value, list):
        return ", ".join(option_label(platform, key, v) or quoted(v) for v in value)
    return quoted(value) if isinstance(value, str) and not _plain_spec(field_specs(platform).get(key) or {}).get(
        "enum") else str(value)


def is_declaration(platform: Any, key: str) -> bool:
    return key in DECLARATIONS.get(canonical_platform(platform) or "", set())


def account_bound(platform: Any, key: str) -> bool:
    return (field_specs(platform).get(key) or {}).get(WIDGET) in ACCOUNT_BOUND_WIDGETS


def choice_key(platform: Any) -> Optional[str]:
    """The network's setting whose choices are the account's own (``board_id``, ``channel_id``), else None."""
    p = provider(platform)
    return next(iter(p.account_choice_fields()), None) if p is not None else None


def generatable(platform: Any, key: str) -> bool:
    """A value a model may write when asked: the network's title and tags (``network_titles.title_rule``) and a
    Threads topic (the ``topic_tag`` widget)."""
    from app.agents.graph.pipeline.network_titles import title_keys

    return key in title_keys(canonical_platform(platform)) or \
        (field_specs(platform).get(key) or {}).get(WIDGET) == "topic_tag"


def default(platform: Any, key: str) -> Any:
    spec = field_specs(platform).get(key) or {}
    if "default" in spec:
        return spec["default"]
    return [] if _plain_spec(spec).get("type") == "array" else None


def _pattern_text(pattern: str) -> str:
    return {r"^https?://\S+$": "an https:// link", r"^\d+$": "a number id", r"^[^<>]*$": "no < or >",
            r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$": "YYYY-MM-DDTHH:MM"}.get(pattern, "")


def _new_word(value: Any, label: Optional[str]) -> bool:
    """A card label that says more than its value: ``public "Public"`` repeats it (tokens)."""
    return bool(label) and label.casefold() != str(value).replace("_", " ").casefold()


def type_text(spec: Mapping, words: Optional[Mapping[str, str]] = None) -> str:
    """"true|false", "everyone|following", "text ≤100, no < or >", "list of mention|follower, ≤3"; with the card's
    ``words`` each option carries its label: 'everyone "Everyone"|following "Accounts you follow"'."""
    s = _plain_spec(spec)
    if "enum" in s:
        words = words or {}
        return "|".join(f'{v} "{words[str(v)]}"' if _new_word(v, words.get(str(v))) else str(v) for v in s["enum"])
    kind = s.get("type")
    if kind == "boolean":
        return "true|false"
    if kind == "array":
        inner = type_text(s.get("items") or {}, words)
        return f"list of {inner}" + (f", ≤{s['maxItems']}" if s.get("maxItems") else "")
    if kind == "integer":
        bounds = "-".join(str(s[k]) for k in ("minimum", "maximum") if k in s)
        return f"number {bounds}".strip()
    bits = ["text"] + ([f"≤{s['maxLength']}"] if s.get("maxLength") else [])
    hint = _pattern_text(str(s.get("pattern") or ""))
    return " ".join(bits) + (f", {hint}" if hint else "")


def allowed_text(platform: Any, key: str, labels: bool = False) -> str:
    """The values a field takes, for a reply: "everyone, following or verified", "at most 100 characters";
    ``labels``: each option by the card's word ("Everyone, Accounts you follow or Verified accounts")."""
    s = _plain_spec(field_specs(platform).get(key) or {})
    values = s.get("enum") or (s.get("items") or {}).get("enum")
    if values:
        values = [(option_label(platform, key, v) if labels else None) or str(v) for v in values]
        return values[0] if len(values) == 1 else ", ".join(values[:-1]) + f" or {values[-1]}"
    if s.get("type") == "boolean":
        if not labels:
            return "on or off"
        return " or ".join(option_label(platform, key, v) or ("On" if v else "Off") for v in (True, False))
    bits = []
    if s.get("maxLength"):
        bits.append(f"at most {s['maxLength']} characters")
    if s.get("maxItems"):
        bits.append(f"at most {s['maxItems']}")
    hint = _pattern_text(str(s.get("pattern") or ""))
    if hint:
        bits.append(hint)
    return ", ".join(bits) or "a value that network takes"


def _words(platform: Any, key: str) -> dict[str, str]:
    return (_CARD_WORDS.get(f"{canonical_platform(platform) or platform}.{key}") or ("", {}))[1]


def captionless(platform: Any) -> dict[str, str]:
    """``{post_type value: its card label}`` of the network's kinds of post that show no caption (a Story:
    ``PostType.caption``); the post's text never goes out with one."""
    p = provider(platform)
    return {t.id: option_label(platform, "post_type", t.id) or t.label for t in (p.post_types() if p else ())
            if not t.caption}


def _field_line(platform: str, key: str, spec: Mapping) -> str:
    flags = [type_text(spec, _words(platform, key))]
    if key == "post_type" and (bare := captionless(platform)):
        flags.append(f"{', '.join(bare)}: shows no caption, only its photo or video goes out")
    value = spec.get("default")
    if "default" in spec and value not in (None, [], ""):
        flags.append(f"default {json.dumps(value)}")
    if spec.get(REQUIRES):
        flags.append("requires " + ", ".join(spec[REQUIRES]))
    if spec.get("x-postory-no-default"):
        flags.append("required to go out")
    if account_bound(platform, key):
        flags.append("per account")
    if is_declaration(platform, key):
        flags.append("the user's own choice")
    if generatable(platform, key):
        flags.append("you may write it")
    return f"{key} ({'; '.join(flags)})"


def network_line(platform: str) -> str:
    specs = field_specs(platform)
    name = canonical_platform(platform) or platform
    if not specs:
        return f"- {name}: no settings"
    line = f"- {name}: " + " · ".join(_field_line(name, k, v) for k, v in specs.items())
    return line


def _choice_lines(state: Any, names: Mapping[str, str]) -> list[str]:
    from app.agents.shared.connected_accounts import connected_accounts

    net_of = {str(a["id"]): a.get("platform") for a in connected_accounts(state)}
    lines = []
    for cid, choices in (state.get(ACCOUNT_CHOICES_KEY) or {}).items():
        key = choice_key(net_of.get(cid)) or "id"
        whose = f"- {names.get(cid, cid).split(' (')[0]} {label(net_of.get(cid), key)}s"
        if choices is None:
            lines.append(f"{whose}: not readable now")
            continue
        listed = ", ".join(f'{c.get("value")} "{c.get("label")}"' for c in choices[:CHOICES_LISTED]) or "none"
        lines.append(f"{whose} ({key}: name): {listed}")
    return lines


def settings_block(state: Any, names: Mapping[str, str]) -> str:
    """The planner's NETWORK SETTINGS block (module docstring); '' with no post on the board or in this turn's
    calendar list (a calendar post's setting opens it onto the board)."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY

    if not state.get("posts") and not state.get(SCHEDULE_LIST_KEY):
        return ""
    from app.agents.shared.connected_accounts import connected_accounts

    platforms = [canonical_platform(a.get("platform")) for a in connected_accounts(state)]
    platforms += [canonical_platform(n.split(" ")[0]) for n in names.values()]
    lines = [network_line(p) for p in dict.fromkeys(p for p in platforms if p)]
    if not lines:
        return ""
    return ("NETWORK SETTINGS (set_settings keys of each network the user has; type, allowed values with the "
            "card's label in quotes — an option means what its label says; default; \"requires\" names what must "
            "hold for it to apply):\n" + "\n".join(lines + _choice_lines(state, names))
            + "\n\n")


# -- an account's own choices: Pinterest boards, Discord channels ----------------------------------
def choosing_accounts(state: Any) -> list[str]:
    """The accounts a board post goes to whose network has a choice of their own (:func:`choice_key`)."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.tools.post_limits import card_account_ids

    choosing = {str(a["id"]) for a in connected_accounts(state) if choice_key(a.get("platform"))}
    found = [c for p in state.get("posts") or [] if isinstance(p, dict) for c in card_account_ids(state, p)]
    return [c for c in dict.fromkeys(found) if c in choosing]


async def read_account_choices(user_id: Any, connection_ids: Iterable[str]) -> dict[str, Optional[list[dict]]]:
    """``{connection id: its choices}`` (None where the read failed: logged, never the turn).

    In a thread on its own loop: the session it holds spans the network's call (a token
    refresh commits on it), never the turn's loop."""
    from app.services.loop_safe_locks import run_coroutine_blocking, run_off_loop

    return await run_off_loop(run_coroutine_blocking, _read_choices_here, user_id, list(connection_ids))


async def _read_choices_here(user_id: Any, connection_ids: Iterable[str]) -> dict[str, Optional[list[dict]]]:
    """:func:`read_account_choices` on the loop it is awaited on — only a worker thread's own. The keyless
    agent-worker asks ``back`` (``services/agent_network_ops``)."""
    import uuid as uuid_mod

    from app.services import agent_network_ops

    if agent_network_ops.keyless():
        ids = [str(c) for c in connection_ids]
        try:
            return agent_network_ops.ask(agent_network_ops.READ_CHOICES, user_id, {"connection_ids": ids})
        except Exception:  # noqa: BLE001 — as below
            logger.warning("[GRAPH:settings] choices of %s unread", ids, exc_info=True)
            return dict.fromkeys(ids)

    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection

    out: dict[str, Optional[list[dict]]] = {}
    db = SessionLocal()
    try:
        for cid in connection_ids:
            try:
                conn = db.query(SocialConnection).filter(SocialConnection.id == uuid_mod.UUID(str(cid)),
                                                         SocialConnection.user_id == uuid_mod.UUID(str(user_id))).first()
                key = choice_key(conn.platform) if conn is not None else None
                out[str(cid)] = await provider(conn.platform).account_choices(db, conn, key) if key else None
            except Exception:  # noqa: BLE001 — a list of choices is a planner fact, never a failed turn
                logger.warning("[GRAPH:settings] choices of %s unread", cid, exc_info=True)
                out[str(cid)] = None
    finally:
        db.close()
    return out


async def load_account_choices(state: Any) -> None:
    """The choices of each account on a board post that has its own, kept for the turn (:data:`ACCOUNT_CHOICES_KEY`)."""
    accounts = choosing_accounts(state)
    known = dict(state.get(ACCOUNT_CHOICES_KEY) or {})
    missing = [c for c in accounts if c not in known]
    if missing and state.get("_user_id"):
        known.update(await read_account_choices(state.get("_user_id"), missing))
    state[ACCOUNT_CHOICES_KEY] = known


def choices_of(state: Any, connection_id: str) -> Optional[list[dict]]:
    """The account's own choices: this turn's read, else read now (worker thread: its own event loop)."""
    known = dict(state.get(ACCOUNT_CHOICES_KEY) or {})
    if connection_id not in known:
        known.update(asyncio.run(_read_choices_here(state.get("_user_id"), [connection_id])))
        state[ACCOUNT_CHOICES_KEY] = known
    return known.get(connection_id)


# -- generate=true ------------------------------------------------------------------------------
def _change_platforms(state: Any, op: Any, change: Any, entry: Optional[Mapping]) -> list[str]:
    """The networks a change names (ids, network), else those of the post's accounts with that key."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.tools.post_limits import card_account_ids

    net_of = {str(a["id"]): canonical_platform(a.get("platform")) for a in connected_accounts(state)}
    ids = change.connection_ids or op.connection_ids
    if ids:
        return list(dict.fromkeys(n for n in (net_of.get(str(i)) for i in ids) if n))
    if network := canonical_platform(change.network or op.network or None):
        return [network]
    own = [net_of.get(c) for c in card_account_ids(state, entry)] if entry else []
    return list(dict.fromkeys(n for n in own if n and change.key in field_specs(n))) or \
        list(dict.fromkeys(n for n in net_of.values() if n and change.key in field_specs(n)))


def _ask_shape(platforms: list[str], key: str) -> tuple[dict, str]:
    """The JSON schema of the generated value and the writing rule, from the network's own facts."""
    from app.agents.graph.pipeline.network_titles import TAGS_ASKED, title_rule

    rules = [r for r in (title_rule(p) for p in platforms) if r is not None]
    if any(r.tags_field == key for r in rules):
        return ({"type": "array", "items": {"type": "string"}},
                f"{TAGS_ASKED} search keywords for the post, one to three words each, in the post's language, no '#'.")
    if any(r.field == key for r in rules):
        limits = [r.max_chars for r in rules if r.field == key and r.max_chars]
        limit = f", at most {min(limits)} characters" if limits else ""
        return ({"type": "string"}, f"one line naming what the post is about{limit}, in the post's language — no "
                "hashtags, no quotes around it, never the post's first line word for word.")
    return ({"type": "string"}, f"one topic for the post, one to three words, at most {TOPIC_MAX} characters, in the "
            "post's language — no '#', no punctuation.")


def fit_generated(platforms: list[str], key: str, value: Any) -> Any:
    """The written value as each network takes it (``network_titles``' fit); None when nothing fits."""
    from app.agents.graph.pipeline.network_titles import fit_tags, fit_title, title_rule

    for rule in (r for r in (title_rule(p) for p in platforms) if r is not None):
        if rule.tags_field == key:
            return fit_tags(rule, value) or None
        if rule.field == key:
            return fit_title(rule, value)
    if not isinstance(value, str):
        return None
    topic = " ".join(value.replace("#", " ").split()).strip(" .,;:!?\"'")
    return topic[:TOPIC_MAX].strip() or None


async def _write_value(state: Any, entry: Mapping, platforms: list[str], key: str) -> Any:
    from app.agents.shared.fence import fence
    from app.services.llm import get_llm_client

    schema, rule = _ask_shape(platforms, key)
    text = "\n\n".join(p for p in entry.get("parts") or [] if p) or str(entry.get("post") or "")
    current = [str((entry.get("per_connection_settings") or {}).get(c, {}).get(key) or "")
               for c in (entry.get("per_connection_settings") or {})]
    networks = ", ".join(provider(p).network_name for p in platforms if provider(p))
    prompt = "\n".join([
        f"Write the {label(platforms[0], key)} of this {networks} post: {rule}",
        "Follow the creator's request where it says more (a tone, a word to use). Answer with JSON only.",
        "", fence("request", str(state.get("_turn_message") or "")),
        "", fence("post", text),
        "", "Its current value: " + (", ".join(v for v in current if v) or "none"),
    ])
    try:
        out = await get_llm_client().complete(
            prompt, schema={"type": "object", "properties": {"value": schema}, "required": ["value"]},
            purpose="settings_generate", model=GENERATE_MODEL, effort="low", max_tokens=400,
            timeout=GENERATE_TIMEOUT_S)
    except Exception:  # noqa: BLE001 — a value not written is the op's refusal, never the turn's
        logger.warning("[GRAPH:settings] %s not written", key, exc_info=True)
        return None
    raw = out.get("value") if isinstance(out, Mapping) else None
    return fit_generated(platforms, key, raw)


def calendar_board_post(state: Any, item: Mapping) -> Optional[dict]:
    """A calendar line's post as the board post it is or will be when opened (``studio_actions.board_post``,
    read only — nothing goes on the board here); None for one not the user's."""
    import uuid as uuid_mod

    from app.database import SessionLocal
    from app.models.user import User
    from app.services import studio_actions
    from app.services.studio_actions import _owned_post

    draft_id = str(item.get("post_id") or "")
    board = next((p for p in state.get("posts") or [] if isinstance(p, dict) and draft_id
                  and str(p.get("saved_draft_id") or "") == draft_id), None)
    if board is not None or not draft_id or not state.get("_user_id"):
        return board
    db = SessionLocal()
    try:
        user = db.get(User, uuid_mod.UUID(str(state.get("_user_id"))))
        post = _owned_post(db, user, draft_id) if user is not None else None
        return studio_actions.board_post(post) if post is not None else None
    finally:
        db.close()


async def fill_generated(state: Any, plan: Any) -> Any:
    """``plan`` with each ``generate=true`` change's value written and fitted (module docstring); a dev stub's
    plan keeps its own values (no model on a stub turn)."""
    from app.agents.graph.pipeline.schedule import stub_plan
    from app.agents.graph.pipeline.schedule_ops import resolve_target

    if stub_plan(state) is not None:
        return plan
    ops = []
    for op in plan.operations:
        if op.action == "set_settings" and any(c.generate for c in op.settings):
            target = resolve_target(state, op)
            entry = target[1] if target and target[0] == "board" else None
            if target and target[0] == "calendar":  # its post's text, as the op will open it
                entry = await asyncio.to_thread(calendar_board_post, state, target[1])
            changes = []
            for change in op.settings:
                if change.generate:
                    platforms = [p for p in _change_platforms(state, op, change, entry) if generatable(p, change.key)]
                    value = await _write_value(state, entry or {}, platforms, change.key) if platforms else None
                    logger.info("[GRAPH:settings] generated %s for %s: %r", change.key, platforms, value)
                    change = change.model_copy(update={"value": json.dumps(value, ensure_ascii=False)
                                                       if value is not None else ""})
                changes.append(change)
            op = op.model_copy(update={"settings": changes})
        ops.append(op)
    return plan.model_copy(update={"operations": ops})


# -- one replan on a refused value --------------------------------------------------------------
REPLAN_CODES = ("settings_invalid", "unknown_setting")
#: Marks a refusal whose replan already ran (or could not run): its line is final.
REPLANNED = "replanned"


def _refusal_text(state: Any, r: Mapping) -> str:
    from app.agents.graph.pipeline.schedule_card_ops import _label as account_label

    params = r.get("params") or {}
    who = ", ".join(account_label(state, c) or str(c) for c in r.get("connection_ids") or []) or "?"
    key, platform = params.get("key") or "", params.get("network") or ""
    if r.get("code") == "unknown_setting":
        return f"- post {r.get('board_n') or '?'}, {who}: {platform} has no setting {key!r}; its keys: " \
               f"{', '.join(field_specs(platform)) or 'none'}"
    errors = "; ".join(f"{e.get('field')}: {e.get('code')}" for e in (params.get("fields") or {}).get("errors") or [])
    return (f"- post {r.get('board_n') or '?'}, {who}: {key}={params.get('value')!s} refused ({errors or 'invalid'}); "
            f"allowed: {type_text(field_specs(platform).get(key) or {}, _words(platform, key))}")


def _feedback(state: Any, refused: list[dict]) -> str:
    return ("\n\nCODE REFUSED THESE SETTINGS FROM YOUR PLAN (its other operations already ran — never repeat "
            "them):\n" + "\n".join(_refusal_text(state, r) for r in refused) +
            "\nAnswer with ONLY set_settings operations that correct them: the key that network has and a value it "
            "takes that the user's words mean (value_quote their words). No value fits their words: no operation.")


#: The turn's replan of refused settings, between its two passes of the apply node: ``{"message", "feedback",
#: "results", "saved"}``; popped by the second pass (:func:`take_retry`).
RETRY_KEY = "_turn_settings_replan"


def ask_replan(state: Any, results: list[dict], saved: dict) -> bool:
    """Whether this turn's refused settings (module docstring) go back to the planner once: the results so far
    kept for the second pass, the feedback for its payload (:func:`replan_line`). The apply node then routes back
    to ``schedule_context`` (a node that called the planner itself would re-run its ops on a resume)."""
    from app.agents.graph.pipeline import schedule as branch
    from app.agents.graph.pipeline.schedule_targets import number_results

    refused = [r for r in results if r.get("op") == "set_settings" and r.get("code") in REPLAN_CODES
               and not (r.get("params") or {}).get(REPLANNED)]
    for r in refused:
        r.setdefault("params", {})[REPLANNED] = True
    if not refused or branch.stub_plan(state) is not None or branch.button_plan(state) is not None:
        return False
    number_results(state, refused)
    state[RETRY_KEY] = {"message": state.get("_turn_message") or "", "feedback": _feedback(state, refused),
                        "results": results, "saved": saved}
    logger.info("[GRAPH:settings] replan asked for %s", [(r.get("code"), (r.get("params") or {}).get("key"))
                                                         for r in refused])
    return True


def replan_line(state: Any) -> str:
    """The planner's feedback on its second pass, '' otherwise."""
    retry = state.get(RETRY_KEY)
    return f"{retry['feedback']}\n\n" if isinstance(retry, dict) and retry.get("feedback") else ""


def take_retry(state: Any) -> Optional[dict]:
    """This turn's replan, once (a stale one of another turn is dropped)."""
    retry = state.get(RETRY_KEY)
    if retry is None:
        return None
    state[RETRY_KEY] = None
    return retry if isinstance(retry, dict) and retry.get("message") == (state.get("_turn_message") or "") else None


async def settings_retry(state: Any, plan: Any, retry: Mapping) -> tuple[list[dict], dict]:
    """The second pass: only the replan's ``set_settings`` ops run; their results take the refused ones' place.
    What it cannot fix keeps its refusal, whose line names the field and its allowed values."""
    from app.agents.graph.pipeline import schedule as branch
    from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY, record_setup_undo

    results, saved = list(retry.get("results") or []), dict(retry.get("saved") or {})
    done = {(str(r.get("session_post_id")), (r.get("params") or {}).get("key")) for r in results
            if r.get("op") == "set_settings" and r.get("ok")}
    ops = []
    for op in (plan.operations if plan is not None else []):
        if op.action != "set_settings":
            continue
        target = branch.resolve_target(state, op)
        post_id = str(target[1].get("id")) if target and target[0] == "board" else ""
        changes = [c for c in op.settings if (post_id, c.key) not in done]  # what pass one set stays as it is
        if changes:
            ops.append(op.model_copy(update={"settings": changes}))
    logger.info("[GRAPH:settings] replan: %s", [(o.position, [(c.key, c.value) for c in o.settings]) for o in ops])
    if not ops or not state.get("_user_id"):
        return results, saved
    again_plan = await fill_generated(state, SchedulePlan(operations=ops))
    kept = list(state.get(TURN_SETUP_UNDO_KEY) or [])
    again, more = await asyncio.to_thread(branch.run_plan, state.get("_user_id"), state, again_plan)
    fresh = list(state.get(TURN_SETUP_UNDO_KEY) or [])
    state[TURN_SETUP_UNDO_KEY] = kept  # the turn's record keeps its first before-state per post (setup_undo)
    for row in fresh:
        record_setup_undo(state, row["post_id"], row["before"], row.get("cancelled") or ())
    for r in again:
        if r.get("op") == "set_settings" and r.get("code") in REPLAN_CODES:
            r.setdefault("params", {})[REPLANNED] = True
    refused = [i for i, r in enumerate(results) if r.get("op") == "set_settings" and r.get("code") in REPLAN_CODES]
    at = refused[0] if refused else len(results)
    rest = [r for i, r in enumerate(results) if i not in refused]
    return rest[:at] + again + rest[at:], {**saved, **more}


__all__ = [
    "ACCOUNT_CHOICES_KEY", "DECLARATIONS", "REPLANNED", "account_bound", "allowed_text", "choice_key", "choices_of",
    "default", "field_specs", "fill_generated", "generatable", "is_declaration", "label", "load_account_choices",
    "RETRY_KEY", "ask_replan", "replan_line", "settings_block", "settings_retry", "take_retry", "type_text",
]

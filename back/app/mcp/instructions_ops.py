"""What ``get_instructions`` and ``update_instructions`` DO — the user's AI instructions.

The DB half of ``tools_instructions.py``:
what Settings → AI instructions holds (``writer`` and ``assistant``, each a text
and an on/off switch) and, per account, what its own page holds (its writer
instructions, the switch that fits drafts to its writing profile and, since,
its bio (About you), writing-profile text and posting language). The
writes go through the app's and the chat's engines: ``creator_settings.set_section``
for a section, ``settings_changes`` for an account (its text, and
``voice_change`` with its plan and readiness gates), ``account_voice.save_settings``
for the bio, the profile text and the language (the account page's own write; a
language sent back to automatic claims the page's one read of it, which the tool
runs after its answer). A refusal is our code and
our words for an API or model reader (``SettingRefused.code`` mapped, never its
chat text); every check runs before the first write.

A text the user saves is model input when Postory drafts; this read returns it
as saved settings, to show or change. Drafting reads ``get_voice_profile``'s
``writer_instructions`` (``engineering.md`` § Conventions).
"""

from __future__ import annotations

from typing import Optional

from app.mcp import links
from app.mcp.accounts import _one_of, publish_platforms
from app.mcp.common import publish_connections
from app.mcp.drafts_ops import caller_user
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.schemas.connectors import MAX_VOICE_PROFILE_CHARS
from app.schemas.creator_settings import MAX_INSTRUCTIONS_CHARS

#: The request's section → the stored key (``settings_changes.SECTION_KEYS``).
SECTIONS = {"writer": "writer_preferences", "assistant": "assistant_preferences"}

#: An account's fields the page's settings write saves, with their caps
#: (``AccountSettingsUpdate``'s): bio, writing-profile text, posting language.
PAGE_FIELDS = {"bio": MAX_INSTRUCTIONS_CHARS, "writing_profile": MAX_VOICE_PROFILE_CHARS, "posting_language": 64}
#: Every field that needs ``connection_id``.
ACCOUNT_FIELDS = frozenset({"account_instructions", "use_writing_profile", *PAGE_FIELDS})


def _page_values(conn) -> dict:
    """The bio, writing profile and posting language as the account page shows them:
    each text the writer reads and whose it is (``user``: the user's own; ``auto``:
    what Postory read); a language set by the user, read from the posts, or none yet."""
    from app.agents.graph.pipeline.account_language import USER_SOURCE
    from app.services.account_settings import get_resolved_bio
    from app.services.voice_profile import resolved_voice_text, user_voice_text

    own_bio = not conn.bio_auto_enabled and conn.bio_override is not None
    language_source = (
        "user" if conn.posting_language_source == USER_SOURCE
        else ("posts" if conn.posting_language_at is not None else None)
    )
    return {
        "bio": {"text": get_resolved_bio(conn) or "", "source": "user" if own_bio else "auto"},
        "writing_profile": {"text": resolved_voice_text(conn), "source": "user" if user_voice_text(conn) else "auto"},
        "posting_language": {"language": conn.posting_language or None, "source": language_source},
    }


def _account_row(db, user, conn, on_ids: set[str]) -> dict:
    from app.mcp.default_account import label_for
    from app.services.voice_profile import voice_ready

    return {
        "connection_id": str(conn.id),
        "platform": conn.platform,
        "handle": conn.platform_username,
        "label": label_for(conn.platform, conn.platform_username),
        "instructions": conn.writer_instructions or "",
        # As the account page shows its switch: on, with a profile to follow.
        "use_writing_profile": str(conn.id) in on_ids,
        "writing_profile_ready": voice_ready(db, conn),
        **_page_values(conn),
    }


def _body(db, user, connections) -> dict:
    from app.services.creator_settings import get_agent_preferences
    from app.services.settings_changes import voice_on_ids

    prefs = get_agent_preferences(db, user)
    on_ids = set(voice_on_ids(db, user, [str(c.id) for c in connections]))
    sections = {
        name: {"text": str((prefs.get(key) or {}).get("content") or ""),
               "enabled": bool((prefs.get(key) or {}).get("enabled", True))}
        for name, key in SECTIONS.items()
    }
    return {
        **sections,
        "accounts": [_account_row(db, user, c, on_ids) for c in connections],
        "settings_url": links.ai_instructions_url(),
    }


def read(caller) -> dict:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        user = caller_user(db, caller)
        return _body(db, user, publish_connections(db, caller))
    finally:
        db.close()


def _invalid(message: str) -> McpFailure:
    return McpFailure(message, code="invalid_argument")


def _check(db, caller, changes: dict):
    """The account a change names (or None), every argument checked; nothing written."""
    sent = {k for k, v in changes.items() if v is not None}
    if not sent - {"connection_id"}:
        raise _invalid("Nothing to change: send at least one field.")
    for field in ("writer", "assistant", "account_instructions"):
        if len(changes.get(field) or "") > MAX_INSTRUCTIONS_CHARS:
            raise _invalid(f"`{field}` is longer than the {MAX_INSTRUCTIONS_CHARS:,} characters instructions hold.")
    for field, cap in PAGE_FIELDS.items():
        if len(changes.get(field) or "") > cap:
            raise McpFailure(f"`{field}` is longer than the {cap:,} characters it holds.",
                             code="invalid_argument", field=field, limit=cap)
    account_fields = sent & ACCOUNT_FIELDS
    if account_fields and changes.get("connection_id") is None:
        names = ' and '.join(f'`{f}`' for f in sorted(account_fields))
        raise _invalid(f"{names} {'need' if len(account_fields) > 1 else 'needs'} `connection_id`.")
    if changes.get("connection_id") is None:
        return None
    return _one_of(db, caller, publish_connections(db, caller), changes["connection_id"], publish_platforms())


def _switch_refusal(db, conn, code: str) -> McpFailure:
    """``voice_change``'s refusal in our words, naming the page that fixes it."""
    from app.services.voice_corpus import archive_voice, voice_corpus_counts
    from app.services.x_data.voice import VOICE_MIN_POSTS

    if code == "voice_plan":
        url = links.buy_url()
        return McpFailure(
            "Fitting drafts to a writing profile is not part of this account's Postory plan.",
            code="plan_required", **({"buy_url": url} if url else {}),
        )
    if code == "voice_not_ready":
        url = links.channel_settings_url(conn.id)
        if not archive_voice(db, conn.id, conn.platform):
            message = "This account has no writing profile yet: the user writes one on the account's page."
            return McpFailure(message, code="writing_profile_not_ready", connection_id=str(conn.id), settings_url=url)
        posts = voice_corpus_counts(db, conn)[0]
        return McpFailure(
            f"This account's writing profile needs at least {VOICE_MIN_POSTS} of its posts in Postory; it has "
            f"{posts}. The user can also write the profile on the account's page.",
            code="writing_profile_not_ready", connection_id=str(conn.id), settings_url=url,
            posts=posts, posts_needed=VOICE_MIN_POSTS,
        )
    if code == "account_gone":
        return McpFailure("That account is not connected to this Postory account.", code="not_found")
    return McpFailure("That change cannot be made here.", code="conflict", settings_url=links.ai_instructions_url())


def _section_after(before: dict, text: Optional[str], enabled: Optional[bool]) -> dict:
    """The section as it will be saved: a text replaces the whole text; the switch
    moves only when sent (the settings page's save keeps it as it is)."""
    return {
        "content": (text.strip() if text is not None else str(before.get("content") or "")),
        "enabled": bool(enabled) if enabled is not None else bool(before.get("enabled", True)),
    }


def _page_update(changes: dict) -> dict:
    """The sent bio / profile / language as the account page saves them
    (``AccountSettingsUpdate``'s fields): a text is the user's own (auto off), ``""``
    hands it back to what Postory reads; a language is the user's, ``""`` automatic."""
    update: dict = {}
    if changes.get("bio") is not None:
        text = changes["bio"].strip()
        update |= {"bio_override": text, "bio_auto_enabled": False} if text else {
            "bio_override": None, "bio_auto_enabled": True}
    if changes.get("writing_profile") is not None:
        text = changes["writing_profile"].strip()
        update |= {"voice_profile_override": text, "voice_profile_auto": False} if text else {
            "voice_profile_override": None, "voice_profile_auto": True}
    if changes.get("posting_language") is not None:
        update["posting_language"] = changes["posting_language"].strip() or None
    return update


def update(caller, changes: dict) -> dict:
    from app.database import SessionLocal
    from app.services import account_voice, settings_changes
    from app.services.creator_settings import get_agent_preferences, set_section
    from app.services.settings_changes import SettingRefused

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        conn = _check(db, caller, changes)
        changed: list[str] = []
        page = _page_update(changes)
        before = _page_values(conn) if conn else {}
        was_on = str(conn.id) in settings_changes.voice_on_ids(db, user, [str(conn.id)]) if conn else False
        # The one gated write first: refused, nothing else is written. The page's
        # values go with it, unsaved, so a profile written in this call counts as ready.
        if changes.get("use_writing_profile") is not None:
            if page:
                account_voice.apply_settings_update(conn, page)
            try:
                settings_changes.voice_change(db, user, conn.id, bool(changes["use_writing_profile"]))
                changed.append("use_writing_profile")
            except SettingRefused as exc:
                if exc.code != "unchanged":
                    db.rollback()
                    raise _switch_refusal(db, conn, exc.code) from None
                if not changes["use_writing_profile"] and conn.voice_matching_enabled:
                    # Shown off already (no profile to follow), stored on: an explicit off
                    # saves it off, as the page's switch does, so a profile written later
                    # does not turn it back on.
                    page["voice_matching_enabled"] = False
        reading = False
        if page:
            _response, reading = account_voice.save_settings(db, conn, page)
            after = _page_values(conn)
            changed += [name for name in PAGE_FIELDS if after[name] != before[name]]
            # The switch as the page shows it moves with a profile written or handed back.
            if "use_writing_profile" not in changed and was_on != (
                    str(conn.id) in settings_changes.voice_on_ids(db, user, [str(conn.id)])):
                changed.append("use_writing_profile")
        for name, key in SECTIONS.items():
            text, enabled = changes.get(name), changes.get(f"{name}_enabled")
            if text is None and enabled is None:
                continue
            was = _section_after(dict(get_agent_preferences(db, user).get(key) or {}), None, None)
            after = _section_after(was, text, enabled)
            moved = [f for f, k in ((name, "content"), (f"{name}_enabled", "enabled")) if after[k] != was[k]]
            if moved:  # none: already so, a success
                set_section(db, user, key, after)
                changed += moved
        if changes.get("account_instructions") is not None:
            try:
                settings_changes.account_instructions_change(db, user, conn.id, changes["account_instructions"])
                changed.append("account_instructions")
            except SettingRefused as exc:
                if exc.code != "unchanged":
                    raise _switch_refusal(db, conn, exc.code) from None
        body = {**_body(db, user, publish_connections(db, caller)), "changed": changed}
        if reading:
            # The page's read of the language from the posts, started by the tool.
            for row in body["accounts"]:
                if row["connection_id"] == str(conn.id):
                    row["posting_language"]["reading"] = True
        return body
    finally:
        db.close()


#: Language reads started after an answer, held until they end.
_READS: set = set()


def start_language_reads(body: dict) -> None:
    """Run the page's read of each account's posting language :func:`update` claimed
    (``account_voice.read_card_language``) on this loop, after the answer."""
    import asyncio

    from app.services.account_voice import read_card_language

    for row in body.get("accounts") or []:
        if (row.get("posting_language") or {}).get("reading"):
            task = asyncio.ensure_future(read_card_language(row["connection_id"]))
            _READS.add(task)
            task.add_done_callback(_READS.discard)


__all__ = ["read", "update", "start_language_reads", "SECTIONS", "PAGE_FIELDS"]

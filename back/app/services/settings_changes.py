"""A setting the user changed by a typed ask in a chat, and its Undo.

The agent "can't, but should" save skills and remember how the user
writes. The user's typed ask is explicit and each change is cheap and reversible, so
the MANAGE branch applies it at once (``agents/graph/pipeline/manage_settings``) and
its reply carries a receipt card (``schemas.session.SettingChange``): what changed,
from what, with Undo and "Open in Settings". Each change below returns that card's
``setting``; :func:`undo` restores its before-value exactly, with no model call, and
only while the setting still holds what the change wrote (an edit made since in
Settings is never overwritten: ``changed``).

What changes, through the path Settings saves it by:

* the AI instructions' ``writer`` / ``assistant`` section (``creator_settings.set_section``);
* one account's writer instructions and its "Write in my style" switch
  (``AccountSettingsUpdate``, as ``PUT /api/accounts/{id}/settings``); the switch turns
  on only with a writing profile to follow (``voice_profile.voice_ready``: the user's own,
  or ``VOICE_MIN_POSTS`` posts) and on a plan with the feature, as the page's;
* a skill: saved, changed or deleted (``mcp/skill_ops``, in-app);
* an element: the same (``mcp/element_ops``, in-app); its images are library files;
* one account's bio, writing-profile text and posting language, through the
  account page's own write (``account_voice.save_settings``, as ``update_instructions``):
  ``section`` ``bio`` · ``writing_profile`` · ``posting_language``, its Undo the columns
  it wrote put back exactly;
* one account's posting times, their switch and its finisher: the change is
  ``update_publish_settings``' own (``mcp/publish_settings_ops``, the engine
  ``publish/account_prefs.apply``); :func:`posting_times_setting` is its card, its Undo
  that engine run with the values before;
* the media library — folders, files and Media settings: ``media_setting_changes``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.models.element import PHOTO_ONLY

#: The settings page section each ``section`` names.
SECTION_KEYS = {"writer": "writer_preferences", "assistant": "assistant_preferences"}


class SettingRefused(Exception):
    """A change or an Undo that cannot run: ``code`` for the client, ``message`` for the user."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def account_label(conn: SocialConnection) -> str:
    """"X @handle", as the chat names an account."""
    from app.services.networks.base import UnsupportedPlatform
    from app.services.networks.registry import get_provider

    try:
        label = get_provider(conn.platform).label
    except UnsupportedPlatform:
        label = conn.platform
    return f"{label} @{conn.platform_username}" if conn.platform_username else label


def _own_connection(db: Session, user: User, connection_id: Any) -> SocialConnection:
    conn = db.query(SocialConnection).filter(
        SocialConnection.id == UUID(str(connection_id)), SocialConnection.user_id == user.id,
    ).first()
    if conn is None:
        raise SettingRefused("account_gone", "That account is no longer connected.")
    return conn


def _write_account(db: Session, conn: SocialConnection, **fields: Any) -> None:
    """``fields`` validated as the account settings page saves them, then written."""
    from pydantic import ValidationError

    from app.schemas.connectors import AccountSettingsUpdate

    try:
        update = AccountSettingsUpdate(**fields).model_dump(exclude_unset=True)
    except ValidationError as exc:
        raise SettingRefused("too_long", "That is longer than the 2,000 characters instructions can hold.") from exc
    from app.services.account_voice import apply_settings_update

    apply_settings_update(conn, update)
    db.commit()


def _clean(text: Optional[str]) -> str:
    return (text or "").strip()


# --------------------------------------------------------------------------- #
# The changes
# --------------------------------------------------------------------------- #
def section_change(db: Session, user: User, section: str, content: str) -> dict:
    """The ``writer`` or ``assistant`` section set to ``content`` (and switched on, so it
    applies), as its card's ``setting``."""
    from pydantic import ValidationError

    from app.services.creator_settings import get_agent_preferences, set_section

    key = SECTION_KEYS[section]
    before = dict(get_agent_preferences(db, user).get(key) or {})
    after = {"content": _clean(content), "enabled": True}
    if _clean(before.get("content")) == after["content"] and before.get("enabled", True):
        raise SettingRefused("unchanged", "Those instructions already say that.")
    try:
        set_section(db, user, key, after)
    except ValidationError as exc:
        raise SettingRefused("too_long", "That is longer than the 2,000 characters instructions can hold.") from exc
    return {
        "what": "instructions", "section": section,
        "before_text": str(before.get("content") or ""), "after_text": after["content"],
        "before_on": bool(before.get("enabled", True)), "after_on": True,
    }


def account_instructions_change(db: Session, user: User, connection_id: Any, content: str) -> dict:
    """One account's own writer instructions set to ``content`` ("" clears them)."""
    conn = _own_connection(db, user, connection_id)
    before = conn.writer_instructions
    after = _clean(content) or None
    if _clean(before) == _clean(after):
        raise SettingRefused("unchanged", "Those instructions already say that.")
    _write_account(db, conn, writer_instructions=after)
    return {
        "what": "instructions", "section": "account", "connection_id": str(conn.id),
        "account": account_label(conn), "before_text": before, "after_text": after,
    }


def voice_change(db: Session, user: User, connection_id: Any, on: bool) -> dict:
    """Writing in the user's style on one account turned ``on`` or off. On needs the
    plan's feature and a writing profile (``voice_ready``), as the page's switch."""
    from app.plans import FEATURE_VOICE_MATCHED
    from app.services.plan_limits import has_feature
    from app.services.voice_corpus import archive_voice, voice_corpus_counts
    from app.services.voice_profile import voice_ready
    from app.services.x_data.voice import VOICE_MIN_POSTS

    conn = _own_connection(db, user, connection_id)
    label = account_label(conn)
    before = bool(conn.voice_matching_enabled)
    posts = voice_corpus_counts(db, conn)[0]
    ready = voice_ready(db, conn, posts)
    # On as the account page shows it: switched on with a profile to write from. A
    # switch on without one writes nothing in the user's style (stage 2:
    # "stop writing in my style" said it turned off two accounts that never had it on).
    if not on and not (before and ready):
        if before:
            # Stored on, shown off (no profile to follow yet): the user's off is saved, as the page's toggle and
            # update_instructions save it, so a profile added later never switches it on against
            # their word. Shown off already, so the reply says so and no card offers an Undo.
            _write_account(db, conn, voice_matching_enabled=False)
        raise SettingRefused("unchanged", f"Writing in your style isn't on for {label}, so there's nothing to turn off.")
    if on:
        if not has_feature(user, FEATURE_VOICE_MATCHED):
            raise SettingRefused("voice_plan", "Writing in your style isn't part of your plan.")
        if not ready and not archive_voice(db, conn.id, conn.platform):
            # Postory reads no posts there (LinkedIn): only a profile the user writes counts.
            raise SettingRefused(
                "voice_not_ready",
                f"I can't write in your style on {label} yet: write its writing profile in Channel settings first.",
            )
        if not ready:
            raise SettingRefused(
                "voice_not_ready",
                f"I can't write in your style on {label} yet: it needs at least {VOICE_MIN_POSTS} of "
                f"your posts there, and Postory has {posts}.",
            )
        if before:
            raise SettingRefused("unchanged", f"Writing in your style on {label} is already on.")
    _write_account(db, conn, voice_matching_enabled=on)
    return {"what": "voice", "connection_id": str(conn.id), "account": label,
            "before_on": before, "after_on": on}


#: An account page's fields a chat sets -> the columns each writes, restored exactly by its Undo.
PAGE_COLUMNS = {
    "bio": ("bio_override", "bio_auto_enabled"),
    "writing_profile": ("voice_profile_override", "voice_profile_auto"),
    "posting_language": ("posting_language", "posting_language_source", "posting_language_at"),
}


def _columns(conn: SocialConnection, section: str) -> dict:
    return {name: (value.isoformat() if isinstance(value := getattr(conn, name), datetime) else value)
            for name in PAGE_COLUMNS[section]}


def _page_view(conn: SocialConnection, section: str) -> tuple[str, Optional[str]]:
    """``(text, source)`` as the account page shows the field: a bio or profile text and whose it is
    (``user`` / ``auto``), a language and where it came from (``user`` / ``posts`` / None)."""
    from app.mcp.instructions_ops import _page_values

    view = _page_values(conn)[section]
    return str(view.get("language") or view.get("text") or ""), view.get("source")


def account_page_change(db: Session, user: User, connection_id: Any, section: str, text: str) -> dict:
    """One account's bio, writing-profile text or posting language set to ``text`` ("" gives it back to
    what Postory reads from the posts), as the account page saves it. ``reading``: a language given back
    claimed the page's read of it, which the caller runs (``account_voice.read_card_language``)."""
    from pydantic import ValidationError

    from app.agents.graph.pipeline.account_language import USER_SOURCE
    from app.agents.tools.post_language import clean_language
    from app.mcp.instructions_ops import PAGE_FIELDS, _page_update
    from app.schemas.connectors import AccountSettingsUpdate
    from app.services.account_voice import save_settings

    conn = _own_connection(db, user, connection_id)
    value = _clean(text)
    if len(value) > PAGE_FIELDS[section]:
        raise SettingRefused("too_long", f"That is longer than the {PAGE_FIELDS[section]:,} characters it can hold.")
    before_text, source = _page_view(conn, section)
    if section == "posting_language":
        language = (clean_language(value) or "").title()[:64]
        if value and not language:
            raise SettingRefused("bad_language", "Which language should posts there be written in?")
        same = (language == before_text and source == USER_SOURCE) if value else source != USER_SOURCE
    else:
        same = (value == before_text and source == "user") if value else source != "user"
    if same:
        raise SettingRefused("unchanged", "That is what it says already.")
    before = _columns(conn, section)
    try:
        update = AccountSettingsUpdate(**_page_update({section: value})).model_dump(exclude_unset=True)
    except ValidationError as exc:
        raise SettingRefused("too_long", "That is too long to save.") from exc
    _response, reading = save_settings(db, conn, update)
    return {
        "what": "instructions", "section": section, "connection_id": str(conn.id), "account": account_label(conn),
        "before_text": before_text, "after_text": _page_view(conn, section)[0],
        "before_fields": before, "after_fields": _columns(conn, section), "reading": bool(reading),
    }


def _undo_page(db: Session, user: User, setting: dict) -> None:
    conn = _own_connection(db, user, setting.get("connection_id"))
    section = setting["section"]
    if _columns(conn, section) != setting.get("after_fields"):
        raise SettingRefused("changed", _CHANGED_PAGE)
    for name, value in (setting.get("before_fields") or {}).items():
        if name.endswith("_at") and isinstance(value, str):
            value = datetime.fromisoformat(value)
        setattr(conn, name, value)
    db.commit()


# --------------------------------------------------------------------------- #
# Posting times
# --------------------------------------------------------------------------- #
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _days(days: tuple[int, ...]) -> str:
    if days == tuple(range(7)):
        return "every day"
    if len(days) > 2 and days == tuple(range(days[0], days[-1] + 1)):
        return f"{DAY_NAMES[days[0]]}–{DAY_NAMES[days[-1]]}"
    return ", ".join(DAY_NAMES[d] for d in days)


def slots_text(weekly: list) -> str:
    """Weekly slots said plainly, each set of days with its times: "Mon–Fri 09:00, 18:00 · Sat 10:00"."""
    by_time: dict[str, set] = {}
    for slot in weekly or []:
        by_time.setdefault(str(slot.get("time")), set()).add(int(slot.get("weekday")))
    groups: dict[tuple, list] = {}
    for clock in sorted(by_time):
        groups.setdefault(tuple(sorted(by_time[clock])), []).append(clock)
    return " · ".join(f"{_days(days)} {', '.join(times)}" for days, times in sorted(groups.items())) or "none"


def publish_value(body: dict) -> dict:
    """What a posting-times change and its Undo compare: ``get_publish_settings``' slots and finisher."""
    slots, finisher = body.get("slots") or {}, body.get("finisher") or {}
    return {
        "slots": sorted(([int(s["weekday"]), str(s["time"])] for s in slots.get("weekly") or []), key=tuple),
        "source": slots.get("source"), "enabled": bool(slots.get("enabled")),
        "finisher": {k: finisher.get(k) for k in ("supported", "enabled", "text", "delay_seconds", "min_parts")},
    }


def publish_text(value: dict) -> str:
    """The card's Before / Now: the times, their switch, and the finisher where the network has one."""
    weekly = [{"weekday": d, "time": t} for d, t in value.get("slots") or []]
    own = "" if value.get("source") == "user" else " (Postory's defaults)"
    lines = [f"{slots_text(weekly)}{own} — {'on' if value.get('enabled') else 'off'}"]
    finisher = value.get("finisher") or {}
    if finisher.get("supported") and (finisher.get("enabled") or finisher.get("text")):
        lines.append(f"Finisher {'on' if finisher.get('enabled') else 'off'}: {finisher.get('text') or '(no text)'}")
    return "\n".join(lines)


def posting_times_setting(connection_id: str, account: str, before: dict, after: dict) -> dict:
    """The card of a posting-times change: ``before`` / ``after`` are ``get_publish_settings``' bodies."""
    old, new = publish_value(before), publish_value(after)
    return {"what": "posting_times", "connection_id": str(connection_id), "account": account,
            "before_text": publish_text(old), "after_text": publish_text(new),
            "before_value": old, "after_value": new}


def posting_times_line(setting: dict, account: str) -> str:
    """What a posting-times change did, plainly: the times added or taken off, the switch, the finisher."""
    old, new = setting.get("before_value") or {}, setting.get("after_value") or {}
    parts: list[str] = []
    if new.get("source") != "user" and old.get("source") == "user":
        parts.append(f"back to Postory's default times ({slots_text(_weekly(new))})")
    else:
        was, now = {tuple(s) for s in old.get("slots") or []}, {tuple(s) for s in new.get("slots") or []}
        if now - was:
            parts.append(f"added {slots_text(_weekly(sorted(now - was)))}")
        if was - now:
            parts.append(f"took off {slots_text(_weekly(sorted(was - now)))}")
        if not (now - was or was - now) and new.get("source") != old.get("source"):
            parts.append("saved these times as your own")
    if new.get("enabled") != old.get("enabled"):
        parts.append(f"turned them {'on' if new.get('enabled') else 'off'}")
    f_old, f_new = old.get("finisher") or {}, new.get("finisher") or {}
    if f_new.get("text") != f_old.get("text"):
        parts.append("set the finisher's text" if f_new.get("text") else "cleared the finisher")
    if f_new.get("enabled") != f_old.get("enabled"):
        parts.append(f"turned the finisher {'on' if f_new.get('enabled') else 'off'}")
    if (f_new.get("delay_seconds"), f_new.get("min_parts")) != (f_old.get("delay_seconds"), f_old.get("min_parts")):
        parts.append("changed when the finisher goes out")
    said = ", ".join(parts[:-1]) + (f" and {parts[-1]}" if len(parts) > 1 else parts[-1]) if parts else "saved"
    return f"Posting times for {account}: {said}. Now: {slots_text(_weekly(new.get('slots') or []))}, " \
           f"{'on' if new.get('enabled') else 'off'}."


def _weekly(pairs: list) -> list[dict]:
    return [{"weekday": d, "time": t} for d, t in pairs]


def _undo_posting_times(db: Session, user: User, setting: dict) -> None:
    """The engine run with the values before (``account_prefs.apply``), only while the account still holds
    what the change wrote."""
    from app.mcp.publish_settings_ops import _body
    from app.services.post_plan import load_prefs
    from app.services.publish.account_prefs import PrefsChange, PrefsRefused, apply

    conn = _own_connection(db, user, setting.get("connection_id"))
    old, new = setting.get("before_value") or {}, setting.get("after_value") or {}
    if publish_value(_body(db, conn, load_prefs(db, conn.id))) != new:
        raise SettingRefused("changed", _CHANGED_PAGE)
    change = PrefsChange()
    if (old.get("slots"), old.get("source")) != (new.get("slots"), new.get("source")):
        change.slots = _weekly(old.get("slots") or []) if old.get("source") == "user" else []
    if old.get("enabled") != new.get("enabled"):
        change.slots_enabled = bool(old.get("enabled"))
    f_old = old.get("finisher") or {}
    if f_old != (new.get("finisher") or {}):
        change.finisher = {"finisher_text": f_old.get("text") or None, "finisher_enabled": bool(f_old.get("enabled")),
                           "finisher_delay_seconds": f_old.get("delay_seconds"),
                           "finisher_min_parts": f_old.get("min_parts")}
    try:
        apply(db, user, conn, change)
    except PrefsRefused as exc:
        db.rollback()
        raise SettingRefused("refused", str(exc.detail)) from exc


def voice_on_ids(db: Session, user: User, connection_ids: list[str]) -> list[str]:
    """Those of ``connection_ids`` writing in the user's style now (on, with the posts it needs)."""
    from app.services.voice_profile import voice_ready

    out = []
    for connection_id in connection_ids:
        try:
            conn = _own_connection(db, user, connection_id)
        except SettingRefused:
            continue
        if conn.voice_matching_enabled and voice_ready(db, conn):
            out.append(str(conn.id))
    return out


def _skill_view(entry: Optional[dict]) -> Optional[dict]:
    if not entry:
        return None
    return {k: entry.get(k) for k in ("id", "slug", "name", "description", "instructions", "kind", "auto_apply", "always",
                                      "enabled", "cover_asset_id")}


def _op_call(fn, *args: Any, sigil: str = "", wanted: Any = None) -> dict:
    """A ``skill_ops`` or ``element_ops`` call; its structured refusal (limit, slug taken, not found) as ours.
    ``sigil`` and ``wanted``: what its command starts with and the new one asked for, so a refused one is named."""
    from app.mcp.errors import McpFailure

    try:
        return fn(*args)
    except McpFailure as exc:
        fields = exc.fields or {}
        if sigil and exc.code == "conflict" and fields.get("slug"):
            command = f"{sigil}{fields['slug']}"
            if fields.get("is_default"):
                raise SettingRefused("skill_is_default", f"{command} is a default skill: its command can't change.") from exc
            raise SettingRefused("slug_taken", f"{command} is already taken. Choose another.") from exc
        if sigil and wanted and exc.code == "invalid_argument" and "slug" in (fields.get("fields") or []):
            first = "start with a letter and use" if sigil == "@" else "use"
            raise SettingRefused("slug_invalid", f"{sigil}{str(wanted).lstrip(sigil)} can't be a command: {first} "
                                 "lowercase letters, digits and single hyphens, 64 characters at most.") from exc
        raise SettingRefused(exc.code or "refused", exc.message) from exc


def skill_save_change(user: User, ref: Optional[str], changes: dict) -> dict:
    """A new skill (``ref`` None) or the given fields of the one ``ref`` names."""
    from app.mcp import skill_ops
    from app.services.studio_replies import _principal

    caller = _principal(user)
    before = _op_call(skill_ops.run_list, caller, ref)["skill"] if ref else None
    if before and {k for k, v in changes.items() if v is not None} == {"cover_asset_id"}:
        if (before.get("cover_asset_id") or "") == changes["cover_asset_id"]:
            raise SettingRefused("unchanged", "That is already its cover." if changes["cover_asset_id"]
                                 else f"/{before['slug']} has no cover of its own.")
    saved = _op_call(skill_ops.run_save, caller, ref, changes, sigil="/", wanted=changes.get("slug"))["skill"]
    return {"what": "skill", "skill_before": _skill_view(before), "skill_after": _skill_view(saved)}


def skill_delete_change(user: User, ref: str) -> dict:
    """The skill ``ref`` names, deleted (its fields kept on the card for Undo)."""
    from app.mcp import skill_ops
    from app.services.studio_replies import _principal

    caller = _principal(user)
    before = _op_call(skill_ops.run_list, caller, ref)["skill"]
    if before.get("is_default"):  # A default is turned off, never deleted
        raise SettingRefused(
            "skill_is_default", f"/{before['slug']} is a default skill: turn it off in Settings, it can't be deleted.")
    _op_call(skill_ops.run_delete, caller, before["id"])
    return {"what": "skill", "skill_before": _skill_view(before), "skill_after": None}


def _element_view(entry: Optional[dict]) -> Optional[dict]:
    if not entry:
        return None
    return {**{k: entry.get(k) for k in ("id", "slug", "name", "category", "text")},
            "asset_ids": [str(i["asset_id"]) for i in entry.get("images") or []],
            # Links, by id: Undo puts them back.
            "voice": (entry.get("voice") or {}).get("id") or "",
            "locations": [str(i["id"]) for i in entry.get("locations") or []],
            "props": [str(i["id"]) for i in entry.get("props") or []],
            "characters": [str(i["id"]) for i in entry.get("characters") or []]}


def element_save_change(user: User, ref: Optional[str], changes: dict) -> dict:
    """A new element (``ref`` None) or the given fields of the one ``ref`` names."""
    from app.mcp import element_ops
    from app.services.studio_replies import _principal

    caller = _principal(user)
    before = _op_call(element_ops.run_list, caller, ref)["item"] if ref else None
    saved = _op_call(element_ops.run_save, caller, ref, changes, sigil="@", wanted=changes.get("slug"))["item"]
    return {"what": "element", "element_before": _element_view(before), "element_after": _element_view(saved)}


def element_delete_change(user: User, ref: str) -> dict:
    """The element ``ref`` names, deleted (its fields kept on the card for Undo; its images stay
    in the media library)."""
    from app.mcp import element_ops
    from app.services.studio_replies import _principal

    caller = _principal(user)
    before = _op_call(element_ops.run_list, caller, ref)["item"]
    _op_call(element_ops.run_delete, caller, before["id"])
    return {"what": "element", "element_before": _element_view(before), "element_after": None}


# --------------------------------------------------------------------------- #
# Undo
# --------------------------------------------------------------------------- #
_CHANGED = "It was changed since — edit it in Settings."
_CHANGED_PAGE = "It was changed since — edit it on the account's page."


def _live_cover(db: Session, user: User, asset_id: Any) -> Optional[str]:
    """``asset_id`` while its file is a live image of the user's, else None."""
    from app.services.skill_covers import live_images

    wanted = UUID(str(asset_id)) if asset_id else None
    return str(wanted) if wanted and live_images(db, user.id, [wanted]) else None


def _same_skill(db: Session, user: User, found, view: dict) -> bool:
    """``found`` still reads as ``view``; its cover counts while its file is there (a card from before
    has none to compare)."""
    if "cover_asset_id" in view and (
            _live_cover(db, user, found.cover_asset_id) != _live_cover(db, user, view["cover_asset_id"])):
        return False
    # ``always`` only on a card on; ``auto_apply`` on one from before it or on.
    return all(getattr(found, k) == view.get(k) for k in ("slug", "name", "description", "instructions", "kind",
                                                          "auto_apply", "always") if view.get(k) is not None)


def _turned(before: Optional[dict], after: Optional[dict]) -> bool:
    """The change itself switched the skill on or off (the chat's ``skill_on``); a switch flipped in
    Settings since is the user's and an Undo of another change leaves it alone."""
    return bool(before and after and before.get("enabled") is not None and after.get("enabled") is not None
                and before["enabled"] != after["enabled"])


def _undo_skill(db: Session, user: User, setting: dict) -> None:
    from app.schemas.skill import CreateSkillRequest, UpdateSkillRequest
    from app.services import skills

    before, after = setting.get("skill_before"), setting.get("skill_after")
    found = skills.get_user_skill(db, user.id, after["id"]) if after and after.get("id") else None
    if after and found is None and after.get("slug"):
        # Deleted, then made again by an Undo: the same skill under a new id, found by its slug.
        found = skills.get_user_skill(db, user.id, after["slug"])
    turned = _turned(before, after)
    if after and found is not None and (not _same_skill(db, user, found, after)
                                        or (turned and found.enabled != after["enabled"])):
        raise SettingRefused("changed", _CHANGED)
    fields = {k: before[k] for k in ("slug", "name", "description", "instructions", "kind", "auto_apply", "always")
              if before.get(k) is not None} if before else {}
    if turned:
        fields["enabled"] = before["enabled"]
    if before and "cover_asset_id" in before:  # a file deleted since is left out; a card from before has none
        fields["cover_asset_id"] = _live_cover(db, user, before["cover_asset_id"]) or ""
    try:
        if before and after:  # changed: back to what it was
            if found is None:
                raise SettingRefused("gone", "That skill was deleted since.")
            skills.update_skill(db, user.id, found.id, UpdateSkillRequest(**fields))
        elif after:  # created: deleted again
            if found is not None:
                skills.delete_skill(db, user.id, found.id)
        elif before:  # deleted: made again as it was (a new id; its slug unless taken since)
            if before.get("enabled") is not None:  # its switch; a card from before has none
                fields["enabled"] = before["enabled"]
            try:
                skills.create_skill(db, user.id, CreateSkillRequest(**fields))
            except skills.SkillSlugTaken:
                db.rollback()
                skills.create_skill(db, user.id, CreateSkillRequest(**{**fields, "slug": None}))
    except skills.SkillCoverUnavailable as exc:  # its file was deleted between the read and the write
        raise SettingRefused("cover_gone", "Its cover was deleted since — edit it in Settings.") from exc
    except skills.SkillLimitReached as exc:
        raise SettingRefused("skill_limit", f"You have {skills.MAX_SKILLS_PER_USER} skills; delete one first.") from exc
    except skills.SkillSlugTaken as exc:
        raise SettingRefused("slug_taken", "Another skill has that slug now — edit it in Settings.") from exc


def _live_links(db: Session, user_id, before: dict, category: str) -> dict:
    """An element card's links to elements still there and of their kind, as a save takes them."""
    from app.services import elements

    def kept(ids: list, kind: str) -> list[str]:
        return [str(i) for i in ids if (e := elements.get_element(db, user_id, i)) is not None and e.category == kind]

    if category == "character":
        voice = kept([before["voice"]] if before.get("voice") else [], "voice")
        return {"voice": voice[0] if voice else "", "locations": kept(before.get("locations") or [], "location"),
                # A card from before 12-12 knows no props: they stay.
                **({"props": kept(before["props"], "prop")} if "props" in before else {})}
    if category in ("voice", "location") or (category == "prop" and "props" in before):
        return {"characters": kept(before.get("characters") or [], "character")}
    return {}


def _undo_element(db: Session, user: User, setting: dict) -> None:
    """As :func:`_undo_skill`; a file deleted since is left out."""
    from app.schemas.element import CreateElementRequest, UpdateElementRequest
    from app.services import elements

    before, after = setting.get("element_before"), setting.get("element_after")
    found = elements.get_element(db, user.id, after["id"]) if after and after.get("id") else None
    if after and found is None and after.get("slug"):
        found = elements.get_element(db, user.id, after["slug"])
    if after and found is not None and not (
            all(getattr(found, k) == after.get(k) for k in ("slug", "name", "text"))
            and [str(i) for i in found.asset_ids or []] == list(after.get("asset_ids") or [])):
        raise SettingRefused("changed", _CHANGED)
    fields: dict = {}
    if before:
        held = [str(i) for i in before.get("asset_ids") or []]
        live = elements.live_files(db, user.id, held)
        fields = {**{k: before[k] for k in ("slug", "name", "text")}, "asset_ids": [i for i in held if i in live]}
        # A card from before categories has none: an element with files was made a prop then.
        # ``text`` was ``other``'s name until 12-06; a character, prop or location keeps photos only since then.
        category = {"text": "other"}.get(before.get("category"), before.get("category"))
        videos = any(a.media_type == "video" for i, a in live.items() if i in fields["asset_ids"])
        if not category or (videos and category in PHOTO_ONLY):
            category = "other" if videos or not fields["asset_ids"] else "prop"
        fields["category"] = category
        if "voice" in before:  # a card from 12-11 on keeps the links: those still there go back
            fields.update(_live_links(db, user.id, before, category))
    try:
        if before and after:
            if found is None:
                raise SettingRefused("gone", "That element was deleted since.")
            elements.update_element(db, user.id, found.id, UpdateElementRequest(**fields))
        elif after:
            if found is not None:
                elements.delete_element(db, user.id, found.id)
        elif before:
            try:
                elements.create_element(db, user.id, CreateElementRequest(**fields), source="agent")
            except elements.ElementSlugTaken:
                elements.create_element(db, user.id, CreateElementRequest(**{**fields, "slug": None}), source="agent")
    except elements.ElementLimitReached as exc:
        raise SettingRefused(
            "element_limit", f"You have {elements.MAX_ELEMENTS_PER_USER} elements; delete one first.") from exc
    except elements.ElementSlugTaken as exc:
        raise SettingRefused("slug_taken", "Another element has that slug now — edit it in Settings.") from exc
    except elements.ElementRefused as exc:  # its images are gone and it has no text; a file gone meanwhile
        raise SettingRefused("element_gone", "Its images were deleted since — edit it in Settings.") from exc


def undo(db: Session, user: User, setting: dict) -> None:
    """Restore what ``setting`` (a card's) changed, exactly as it was before; refused
    (``SettingRefused``) once undone, or when the setting no longer holds what it wrote."""
    from app.services.creator_settings import get_agent_preferences, set_section

    if setting.get("undone"):
        raise SettingRefused("undone", "That change was already undone.")
    what = setting.get("what")
    if what == "skill":
        _undo_skill(db, user, setting)
    elif what == "element":
        _undo_element(db, user, setting)
    elif what == "posting_times":
        _undo_posting_times(db, user, setting)
    elif what == "media":  # the media library
        from app.services.media_setting_changes import undo_media

        undo_media(db, user, setting)
    elif what == "instructions" and setting.get("section") in PAGE_COLUMNS:
        _undo_page(db, user, setting)
    elif what == "instructions" and setting.get("section") in SECTION_KEYS:
        key = SECTION_KEYS[setting["section"]]
        now = get_agent_preferences(db, user).get(key) or {}
        if _clean(now.get("content")) != _clean(setting.get("after_text")):
            raise SettingRefused("changed", _CHANGED)
        set_section(db, user, key, {"content": setting.get("before_text") or "",
                                    "enabled": bool(setting.get("before_on", True))})
    elif what == "instructions":
        conn = _own_connection(db, user, setting.get("connection_id"))
        if _clean(conn.writer_instructions) != _clean(setting.get("after_text")):
            raise SettingRefused("changed", _CHANGED)
        _write_account(db, conn, writer_instructions=setting.get("before_text"))
    elif what == "voice":
        conn = _own_connection(db, user, setting.get("connection_id"))
        if bool(conn.voice_matching_enabled) != bool(setting.get("after_on")):
            raise SettingRefused("changed", _CHANGED)
        _write_account(db, conn, voice_matching_enabled=bool(setting.get("before_on")))
    else:
        raise SettingRefused("unknown", "That change can't be undone here.")


def undo_in_log(db: Session, user: User, log: Any, offer_id: str) -> Optional[list]:
    """The Undo of the ``settings_change`` card ``offer_id`` in a chat's card log: the
    change restored (:func:`undo`) and the log with that card marked ``undone``; None when
    the chat holds no such card."""
    out, found = [], False
    for entry in log or []:
        if not isinstance(entry, dict):
            out.append(entry)
            continue
        cards = []
        for card in entry.get("cards") or []:
            if (isinstance(card, dict) and card.get("kind") == "settings_change"
                    and card.get("offer_id") == offer_id and isinstance(card.get("setting"), dict)):
                undo(db, user, card["setting"])
                card = {**card, "setting": {**card["setting"], "undone": True}}
                found = True
            cards.append(card)
        out.append({**entry, "cards": cards})
    return out if found else None


__all__ = [
    "PAGE_COLUMNS", "SettingRefused", "account_instructions_change", "account_label", "account_page_change",
    "element_delete_change", "element_save_change",
    "posting_times_line", "posting_times_setting", "publish_value", "section_change", "skill_delete_change",
    "skill_save_change", "slots_text", "undo", "undo_in_log", "voice_change",
]

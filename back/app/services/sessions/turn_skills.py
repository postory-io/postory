"""A chat turn's skills, as the send and the create write them.

The request's ``skill_ids`` are resolved to the user's own skills (a foreign or unknown
id is dropped) for that turn alone; a new chat's wait, as ids, for its first turn and are
resolved at its dispatch. Chips past MAX_TURN_SKILLS are refused (``skill_limit_reached``),
never dropped. A routed turn also gets the catalog of every skill that is on (``services.skills.catalog``, each entry with its id:
what the agent and the intent router choose from by "when to use"), the user's ``always`` skills and
their Writing style (attached by code to the work of their kind).
A skill an ``@slug`` item's text names (``element_text``) joins the chips when the message
names the item, under the same cap.
A routed turn also gets the skills its typed words name that the catalog does not hold, those typed as their
``/slug`` (:func:`named_delta`): what ``use_skill`` may take besides, and those it
can't, for the reply to say. A typed ``/slug`` is applied by no code here: a chip says so, else the agent reads the
message (the default Fix & Format too, named by its ``/slug`` alone).
What the graph does with them: ``agents/shared/turn_skills.py``.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from app.agents.shared.constants import GENERATE_IMAGE_INTENT, RECREATE_INTENT, TRANSLATE_INTENT
from app.agents.shared.turn_named import ELEMENT, SKILL, TURN_NAMED_KEY, skill_slugs
from app.agents.shared.turn_quotes import stands_in
from app.agents.shared.turn_skills import (
    ACTIVE_SKILLS_KEY, ALWAYS_SKILLS_KEY, APPLIED_KINDS, CREATE_SKILLS_KEY, NAMED_SKILLS_KEY, SKILL_CATALOG_KEY,
    SKILLS_RECORDED_KEY, TURN_SKILLS_KEY, WRITING_STYLE_KEY, MAX_TURN_SKILLS, fold_name, merge, user_entries,
)
from app.models.skill import Skill
from app.models.user import User
from app.schemas.session import CreateSessionRequest, SendMessageRequest
from app.services.coded_http_error import CodedHTTPException
from app.services.post_format import POST_FORMAT_SLUG, formatter_rows
from app.services.skill_defaults import internal_catalog
from app.services.skills import SKILL_LIMIT_REACHED, always_skills, catalog as skill_catalog, resolve_skills, writing_style

#: The button intents that still go through the intent router (posts_workflow.posts_entry):
#: only their turns read the skill catalog.
ROUTED_INTENTS = (None, RECREATE_INTENT, TRANSLATE_INTENT)
#: The turns whose words a model reads: skills past the cap refuse them.
_SKILL_INTENTS = (*ROUTED_INTENTS, GENERATE_IMAGE_INTENT)


#: A typed ``/slug`` with nothing glued to it, as the composer reads one
#: (``front/src/components/skills/skillText.ts`` TYPED_SLUG).
_TYPED_SLUG = re.compile(r"(^|\s)/([a-z0-9]+(?:-[a-z0-9]+)*)(?=\s|$)", re.IGNORECASE)


def typed_slugs(text: str) -> list[str]:
    """Every ``/slug`` typed in ``text``, lowercase, in order, each once (a skill or not)."""
    return list(dict.fromkeys(m.group(2).lower() for m in _TYPED_SLUG.finditer(text or "")))


def turn_named(db, user_id, typed: str, items: Iterable[dict]) -> dict[str, Any]:
    """The state naming what ``typed`` (the message as typed) names by command: its elements ``items``
    (``Expanded.refs``) and the user's skills, off ones too; None with none."""
    items, slugs = list(items), skill_slugs(typed)
    rows = {s.slug: s for s in db.query(Skill).filter(Skill.user_id == user_id, Skill.slug.in_(slugs))} if slugs else {}
    skills = [{"id": str(rows[s].id), "slug": s, "name": rows[s].name} for s in slugs if s in rows]
    return {TURN_NAMED_KEY: {"typed": typed, ELEMENT: items, SKILL: skills} if items or skills else None}


def typed_slug_chars(message: str, slugs: Iterable[Any]) -> int:
    """The characters the typed ``/slug``s of ``slugs`` take in ``message``: each ``/``,
    its slug and the one blank beside it (``cut_skill_slugs`` cuts no more; the composer counts the same,
    ``skillText.ts`` skillSlugChars)."""
    wanted = {str(s).lower() for s in slugs if s}
    if not wanted:
        return 0
    return sum(len(m.group(2)) + 2 for m in _TYPED_SLUG.finditer(message or "") if m.group(2).lower() in wanted)


def cut_skill_slugs(message: str, slugs: Iterable[Any], *, keep_bare: bool = True) -> str:
    """``message`` without the typed ``/slug`` of each of the turn's skills: the composer
    keeps them in the text (the chat shows them in the accent colour), while the router
    and the writers read the words alone, so no slug reaches a post. Only the exact slugs
    of the turn's resolved skills — a structured fact, never a guess at words
    — each with one blank beside it; the words as typed when nothing else is left
    (``keep_bare``; off: what is left, blank too)."""
    wanted = {str(s).lower() for s in slugs if s}
    if not wanted or "/" not in (message or ""):
        return message
    cuts: list[tuple[int, int]] = []
    for match in _TYPED_SLUG.finditer(message):
        if match.group(2).lower() not in wanted:
            continue
        start, end = match.start(2) - 1, match.end(2)
        if message[end:end + 1] in (" ", "\t"):
            end += 1
        elif start > 0 and message[start - 1] in (" ", "\t"):
            start -= 1
        elif (start == 0 or message[start - 1] == "\n") and message[end:end + 1] == "\n":
            end += 1
        cuts.append((max(start, cuts[-1][1]) if cuts else start, end))
    if not cuts:
        return message
    rest, at = "", 0
    for start, end in cuts:
        rest, at = rest + message[at:start], end
    rest += message[at:]
    return rest if rest.strip() or not keep_bare else message


def create_skills_state(db, current_user: User, data: CreateSessionRequest, *,
                        element_ids: Iterable[Any] = ()) -> dict[str, Any]:
    """A new chat's skills, kept as ids for its first turn and resolved at its dispatch
    (``turn_skills_delta``): one deleted or turned video meanwhile never applies.
    Chips past MAX_TURN_SKILLS are refused (R2-03), those its elements name counted
    (``element_ids``; the turn reads them again, so only the chips are kept)."""
    element_ids = list(element_ids)
    if data.skill_ids or element_ids:
        refuse_overflow(room_overflow(db, current_user.id, [*(data.skill_ids or []), *element_ids]))
    if not data.skill_ids:
        return {}
    ids = [str(s.id) for s in resolve_skills(db, current_user.id, data.skill_ids)]
    return {CREATE_SKILLS_KEY: ids} if ids else {}


def _rows(db, user_id, ids: Iterable[Any]) -> list:
    """The user's skills of ``ids`` a turn may apply, in order, uncut."""
    wanted = [i for i in ids if i]
    return [s for s in resolve_skills(db, user_id, wanted) if s.kind in APPLIED_KINDS] if wanted else []


def room_overflow(db, user_id, skill_ids: Any) -> Optional[dict]:
    """``{limit}`` when the chosen ``skill_ids`` pass MAX_TURN_SKILLS, else None:
    the caller refuses the request, so a chosen skill is never dropped in silence."""
    return _overflow(_rows(db, user_id, skill_ids or []))


def _overflow(own: list) -> Optional[dict]:
    if len({s.id for s in own}) <= MAX_TURN_SKILLS:
        return None
    return {"limit": MAX_TURN_SKILLS}


def overflow_words(overflow: dict, what: str) -> str:
    """Why a ``what`` (a message, a run) has too many skills, and what to take out."""
    return (f"A {what} takes at most {overflow['limit']} skills, those its elements name included: remove a "
            "skill, or an element that names one.")


def refuse_overflow(overflow: Optional[dict]) -> None:
    """The app's coded refusal of :func:`room_overflow` (422 ``skill_limit_reached``)."""
    if overflow is None:
        return
    raise CodedHTTPException(
        422,
        overflow_words(overflow, "message"),
        code=SKILL_LIMIT_REACHED, fields=overflow,
    )


def create_skill_ids(state: dict) -> list[str]:
    """The ids a new chat's first turn still waits to apply ([] once it was dispatched)."""
    ids = (state or {}).get(CREATE_SKILLS_KEY)
    return [str(i) for i in ids if i] if isinstance(ids, list) else []


#: At most this many skills a message names are offered to its turn.
_MAX_NAMED = 10


def named_delta(db, user_id, typed: str, skip: Iterable[str], chips_sent: bool, full: bool = False,
                listed: Iterable[str] = ()) -> dict[str, Any]:
    """What ``typed`` (the message as typed) may have the agent use by name, for this turn alone: the user's skills
    not in ``skip`` (ids), whose whole name or slug stands in it (of those in ``listed``, the catalog's, only one
    typed as its ``/slug``). One that cannot
    apply says why by its row, ``cannot``: "off" or "full" (``full``: the turn already holds the most
    skills it can), for the reply to say; one a usable skill shares its name with is left to that skill. Which of
    them the message asks to use is the agent's to read. ``chips_sent``: the request says which typed
    ``/slug``s are chips, so another one names nothing (a chip removed on the web applies no more); one
    no chip can be made of ("/hook.", by the composer's rule) still does."""
    if not typed.strip():
        return {NAMED_SKILLS_KEY: None}
    words, skip = _TYPED_SLUG.sub(" ", typed) if chips_sent else typed, set(skip)
    commands, listed = set(skill_slugs(words)), set(listed)
    rows = db.query(Skill.id, Skill.slug, Skill.name, Skill.always, Skill.auto_apply, Skill.enabled,
                    Skill.is_default).filter(Skill.user_id == user_id).order_by(Skill.order, Skill.created_at)
    usable, cannot, used = [], [], set()
    for skill_id, slug, name, always, auto_apply, enabled, is_default in rows:
        if not (stands_in(words, name) or stands_in(words, slug)):
            continue
        # Attached to its work already: nothing to take.
        if always and auto_apply and enabled:
            used.add(fold_name(name))
            continue
        why = "off" if not enabled else None
        if why is None:
            used.add(fold_name(name))
        # The default Fix & Format runs every format by itself and its name is an everyday ask ("fix & format it"): only
        # its typed /command, as its chip, makes it a skill of the turn. Off, the built-in rules format.
        formatter = is_default and slug == POST_FORMAT_SLUG
        # One not used automatically is called by its typed /slug alone: its name in plain words is a request
        # its "when to use" may fit, which only a skill used automatically answers.
        if str(skill_id) in skip or (formatter and not enabled) or (
                (formatter or str(skill_id) in listed or not auto_apply) and slug not in commands):
            continue
        entry = {"id": str(skill_id), "slug": slug, "name": name}
        why = why or ("full" if full else None)
        (cannot if why else usable).append({**entry, "cannot": why} if why else entry)
    named = usable + [n for n in cannot if n["cannot"] == "full" or fold_name(n["name"]) not in used]
    return {NAMED_SKILLS_KEY: named[:_MAX_NAMED] or None}


def turn_skills_delta(db, current_user: User, session, data: SendMessageRequest, *, typed: Optional[str] = None,
                      element_ids: Iterable[Any] = (), generation: bool = False) -> dict[str, Any]:
    """This turn's skills: the request's own, and the router's catalog for a routed turn. Written every turn, so a chip applies only to the
    turn it was sent with. A new chat's first turn whose request does not name
    ``skill_ids`` (its page's own first send, the Retry, an MCP or API caller) takes those
    the chat was created with; one that sends them, ``[]`` too, takes its own — a chip
    removed before the send applies no more. ``element_ids``: the skills the
    message's elements name, after the chips. ``typed``: the user's own
    words ("": none of it is theirs, a feed item's), the message's when not given. ``generation``: a
    ``generate_post`` request, whose ``skill_ids`` are a field: a ``/slug`` it types names its skill beside them."""
    state = session.state or {}
    wanted = data.skill_ids if "skill_ids" in data.model_fields_set else create_skill_ids(state)
    element_ids = list(element_ids)
    manual_rows = _rows(db, current_user.id, [*(wanted or []), *element_ids])
    # The chips this request sent, or the skills its items name: past the cap, refused (R2-03).
    if data.skill_ids or (element_ids and data.intent in _SKILL_INTENTS):
        refuse_overflow(_overflow(manual_rows))
    # The router's picks follow the chips (``agents/shared/turn_skills.apply_router_skills``).
    chosen_skills = merge(user_entries(db, current_user.id, manual_rows), [])
    catalog: list[dict] = []
    named: dict[str, Any] = {NAMED_SKILLS_KEY: None}
    if data.intent in ROUTED_INTENTS:
        chosen = {s.get("slug") for s in chosen_skills}
        # Each entry keeps the id read with its description: a pick resolves to it.
        formatters = {str(row.id) for row in formatter_rows(db, current_user)}
        catalog = [{**c, **({"formatter": True} if c["id"] in formatters else {})}
                   for c in skill_catalog(db, current_user.id, kinds=APPLIED_KINDS) if c["slug"] not in chosen]
        # Postory's internal skills (the Video Director): in code, no row; a slug of the user's own wins.
        catalog += [c for c in internal_catalog() if c["slug"] not in chosen | {x["slug"] for x in catalog}]
        full = len(chosen_skills) >= MAX_TURN_SKILLS  # a catalogued one the message names is left out too, and said
        skip = {s["id"] for s in chosen_skills}
        named = named_delta(db, current_user.id, data.message if typed is None else typed, skip,
                            "skill_ids" in data.model_fields_set and not generation, full,
                            () if full else {c["id"] for c in catalog})
    # Attached by code to the work of their kind on every turn that writes or draws.
    always = always_skills(db, current_user.id)
    return {**named, TURN_SKILLS_KEY: chosen_skills, ACTIVE_SKILLS_KEY: chosen_skills,
            SKILL_CATALOG_KEY: catalog, CREATE_SKILLS_KEY: None, SKILLS_RECORDED_KEY: None,
            ALWAYS_SKILLS_KEY: user_entries(db, current_user.id, always, auto=True) or None,
            WRITING_STYLE_KEY: writing_style(db, current_user.id)}

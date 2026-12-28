"""A turn's skills: the user's saved instructions the agent follows this turn (
as in Claude Code).

Every skill that is on reaches a turn one of these ways — never one that is off:

* **chosen by the model** — the turn's catalog (``SKILL_CATALOG_KEY``: slug, kind and "when to use" of every
  skill that is on, used automatically (``auto_apply``) and not ``always``, ``services.skills.catalog``) rides the turn as a short block; the Home agent
  (agent v2) loads one whose "when to use" fits the request with ``use_skill`` (:func:`take_skill`) —
  its whole text, and a part of a long default by topic (``part``) — and the older graph's intent router names
  them (``RouteDecision.skill_names``; ``routing.route_mapper`` keeps only names in that catalog);
* **manual** — the composer's ``/`` chips, sent as ``skill_ids`` (``sessions.chat.
  build_turn_state_delta`` resolves the user's own into ``TURN_SKILLS_KEY``; a new chat's
  ``skill_ids`` wait in it for its first turn, ``CREATE_SKILLS_KEY``), for that turn alone;
* **named** — a skill this message names by its name or a typed ``/slug`` (``NAMED_SKILLS_KEY``, written at the
  send from the typed words alone; one off said, not applied): the Home agent takes it with the same
  ``use_skill``. A typed ``/slug`` no chip sent (an API or MCP caller's) is one of these: never
  applied before the agent read the message, so "delete the skill /x" applies nothing;
* **always** — attached by code to every piece of work of its kind, never chosen (``ALWAYS_SKILLS_KEY``): a
  general one to every post writer (:func:`writer_skills_section`), the default Writing style as the writers' own
  style rules (``WRITING_STYLE_KEY``, ``post_guidelines.writer_rules``); an image one to every image
  (``images.jobs``), a video one to every video (``videos.inputs``), on every surface.

Applied by kind: ``general`` to text, and to a picture or a clip when chosen for it; ``image`` to images only;
``video`` to AI videos only (the agent's video offer passes the turn's to the clip, ``video_adapters``; a clip
asked outside a turn picks its own, ``videos.skills``). What a reply applied is logged (``SKILLS_USED_LOG_KEY``) and bound to that reply's
message as ``skills_used`` (``services/sessions/skills_used.py``) — logged where the skill
text reaches a model: the route for a chat reply or an image (their prompts always carry
it), the posts pipeline for a writer (``dispatch``, ``edits``, ``thread_edits``), so a reply
whose writer never read a skill never names it; an ``always`` one is not logged (it is every turn's). A skill
weighs as the user's message: a count, length or language it sets is quoted from it
(``turn_quotes.skill_texts``). A skill wins over the faithful option of pasted text in a single post; with
several posts, post 1 stays the faithful one (``briefs.build_brief``). The user's "keep my wording" or an only-add
wins over a skill (:func:`writer_skills_apply`).
"""

from __future__ import annotations

import html
import json
import logging
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any, Iterable, Optional

from app.agents.shared.fence import FENCE_NOTE, neutral

logger = logging.getLogger(__name__)

#: This turn's chosen skills — the manual ones:
#: ``[{id, slug, name, kind, instructions, auto}]``.
TURN_SKILLS_KEY = "_turn_skills"
#: A new chat's ``skill_ids`` waiting for its first turn (``sessions.create``): resolved
#: at that turn's dispatch, kept until it is dispatched.
CREATE_SKILLS_KEY = "_turn_skills_from_create"
#: The skills this message names that its catalog does not hold: ``[{id, slug, name}]``.
NAMED_SKILLS_KEY = "_named_skills"
#: The turn's catalog: ``[{id, slug, name, kind, description[, parts][, formatter]}]`` of the user's skills that
#: are on and not ``always``, the manual ones left out; ``formatter`` marks the default Fix & Format, which the Home
#: agent's format actions run by themselves (:func:`agent_catalog`). A pick resolves to the id shown.
SKILL_CATALOG_KEY = "_skill_catalog"
#: The user's ``always`` skills that are on, as entries, but the default Writing style: attached by code to every
#: piece of work of their kind.
ALWAYS_SKILLS_KEY = "_always_skills"
#: The writers' style rules (``post_guidelines.writer_rules``' ``style``): absent or None — the default Writing
#: style as shipped; "" — off; text — the user's edited rules (``services.skills.writing_style``).
WRITING_STYLE_KEY = "_writing_style"
#: What this turn applies: the manual skills, then the router's, each with ``auto``.
ACTIVE_SKILLS_KEY = "_active_skills"
#: ``[{turn_id, skills: [{id, slug, name, auto[, source]}]}]``: each turn's
#: applied skills, keyed by its task id (``_turn.task_id``, the id photo billing uses), one
#: entry a turn (/14).
SKILLS_USED_LOG_KEY = "_skills_used_log"
#: The ids this turn already logged (reset every turn, ``sessions.turn_skills``): a second
#: writer of the same turn adds to its entry, never a second one.
SKILLS_RECORDED_KEY = "_skills_recorded"

#: At most this many skills apply to one turn (a request's ``skill_ids`` too).
MAX_TURN_SKILLS = 5
#: The kinds a chat turn applies: a video one reaches the turn's video offer (``video_adapters``).
APPLIED_KINDS = ("general", "image", "video")
TEXT_KINDS = ("general",)
IMAGE_KINDS = ("general", "image")
VIDEO_KINDS = ("general", "video")
#: The kinds the older graph's intent router may name (its routes write text and draw pictures, no video).
ROUTER_KINDS = ("general", "image")
#: The image model's share of a turn's skills: their text past this is cut.
IMAGE_GUIDANCE_MAX = 4000


def skill_entry(skill: Any, *, auto: bool = False, parts: Iterable[str] = ()) -> dict:
    """A skill row as a turn keeps it; ``parts``: the keys of a default's reference parts read with it, their text
    after its instructions (:func:`with_parts`)."""
    entry = {
        "id": str(skill.id), "slug": skill.slug, "name": skill.name, "kind": skill.kind,
        "instructions": skill.instructions, "auto": auto,
    }
    return with_parts(entry, parts) if parts and getattr(skill, "is_default", False) else entry


def skill_parts(slug: str) -> tuple:
    """A default's reference parts (``skill_defaults.parts_of``); none for any other skill."""
    from app.services.skill_defaults import parts_of

    return parts_of(slug)


def with_parts(entry: dict, keys: Iterable[str]) -> dict:
    """``entry`` with the text of its default's parts ``keys`` after its instructions, each once, in the default's
    order (an unknown key is dropped); ``parts`` names those read."""
    have = list(entry.get("parts") or [])
    wanted = [k for k in dict.fromkeys([*have, *keys]) if k]
    parts = [p for p in skill_parts(entry.get("slug") or "") if p["key"] in wanted]
    new = [p for p in parts if p["key"] not in have]
    if not new:
        return entry
    text = str(entry.get("instructions") or "") + "".join(f"\n\n## {p['title']}\n{p['text']}" for p in new)
    return {**entry, "instructions": text, "parts": [p["key"] for p in parts]}


def turn_entries(skills: Iterable[Any], *, auto: bool = False, kinds: tuple[str, ...] = APPLIED_KINDS) -> list[dict]:
    """The rows a turn may apply, as entries (a video skill is left out; ``kinds``: an AI video's,
    ``videos.skills.VIDEO_KINDS``)."""
    return [skill_entry(s, auto=auto) for s in skills if s.kind in kinds][:MAX_TURN_SKILLS]


def user_entries(db: Any, user_id: Any, skills: Iterable[Any], *, auto: bool = False,
                 kinds: tuple[str, ...] = APPLIED_KINDS) -> list[dict]:
    """:func:`turn_entries` with each skill's ``@slug`` elements put in as they are
    now; an entry names the items it read (``elements``)."""
    from app.services.element_text import expand_entries

    return expand_entries(db, user_id, turn_entries(skills, auto=auto, kinds=kinds))


def _entries(value: Any) -> list[dict]:
    return [s for s in value if isinstance(s, dict) and s.get("id")] if isinstance(value, list) else []


def called_ids(state: Any) -> list[str]:
    """The ids of the skills the user called on this turn (a chip, a typed /slug)."""
    return [str(s["id"]) for s in _entries(state.get(TURN_SKILLS_KEY))]


def active_skills(state: Any, kinds: tuple[str, ...] = APPLIED_KINDS) -> list[dict]:
    """This turn's applied skills of ``kinds``, in order."""
    return [s for s in _entries(state.get(ACTIVE_SKILLS_KEY)) if s.get("kind") in kinds]


def always_entries(state: Any, kinds: tuple[str, ...]) -> list[dict]:
    """The user's ``always`` skills of ``kinds`` (``ALWAYS_SKILLS_KEY``), but those the turn applies already."""
    have = {s.get("id") for s in _entries(state.get(ACTIVE_SKILLS_KEY))}
    return [s for s in _entries(state.get(ALWAYS_SKILLS_KEY)) if s.get("kind") in kinds and s["id"] not in have]


def writing_style(state: Any) -> Optional[str]:
    """``post_guidelines.writer_rules``' ``style`` for this turn (``WRITING_STYLE_KEY``)."""
    value = state.get(WRITING_STYLE_KEY) if state is not None else None
    return value if isinstance(value, str) else None


def merge(manual: list[dict], auto: list[dict]) -> list[dict]:
    """Manual first, then the router's; one entry per skill, at most MAX_TURN_SKILLS."""
    out: list[dict] = []
    for entry in [*manual, *auto]:
        if entry["id"] not in {s["id"] for s in out}:
            out.append(entry)
    return out[:MAX_TURN_SKILLS]


# ─── the router ────────────────────────────────────────────────────────────────
def _catalog(state: Any) -> list[dict]:
    return [c for c in state.get(SKILL_CATALOG_KEY) or [] if isinstance(c, dict) and c.get("slug")]


def agent_catalog(state: Any) -> list[dict]:
    """The catalog the Home agent takes from (``use_skill``): every kind, without the default Fix & Format, whose
    rules every format action runs by (``post_format.user_format``) and logs (:func:`record_format`)."""
    return [c for c in _catalog(state) if not c.get("formatter")]


def router_catalog(state: Any) -> list[dict]:
    """The catalog the older graph's intent router reads: its kinds alone (:data:`ROUTER_KINDS`)."""
    return [c for c in _catalog(state) if c.get("kind", "general") in ROUTER_KINDS]


def catalog_block(state: Any, catalog: Optional[list[dict]] = None) -> str:
    """The ``<available_skills>`` block of ``catalog`` (None: the router's, :func:`router_catalog`), or "" when
    the user has none to apply: each skill's slug and "when to use", its kind when not general, and the topics of a
    long default's parts."""
    catalog = router_catalog(state) if catalog is None else catalog
    if not catalog:
        return ""
    rows = []
    for c in catalog:
        kind = c.get("kind") or "general"
        attrs = f' name="{html.escape(c["slug"])}"' + (f' kind="{html.escape(kind)}"' if kind != "general" else "")
        parts = c.get("parts") or []
        topics = (" Parts: " + ", ".join(html.escape(str(p.get("key"))) for p in parts) + ".") if parts else ""
        rows.append(f'<skill{attrs}>{html.escape(str(c.get("description") or ""))}{topics}</skill>')
    body = "\n".join(rows)
    return f"\n<available_skills>\n{body}\n</available_skills>\n"


def router_picks(state: Any, node_input: Any) -> list[str]:
    """The router's ``skill_names`` that are in this turn's catalog, in its order: a name
    the catalog does not hold (a made-up one, a manual skill's) is dropped."""
    raw = node_input.model_dump() if hasattr(node_input, "model_dump") else node_input
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    names = raw.get("skill_names") if isinstance(raw, dict) else None
    if not isinstance(names, list):
        return []
    known = {c.get("slug") for c in router_catalog(state)}
    picked: list[str] = []
    for name in names:
        slug = name.strip().lstrip("/").lower() if isinstance(name, str) else ""
        if slug in known and slug not in picked:
            picked.append(slug)
    return picked[:MAX_TURN_SKILLS]


def load_picked(user_id: Any, slugs: list[str], catalog: Any = None) -> list[dict]:
    """The user's skills by the router's names, as auto entries (one query): each name
    resolves to the id the catalog showed it with, and the row applies only while it is
    still the user's, on and of a kind a turn applies — a skill turned off, deleted or re-slugged meanwhile never
    applies."""
    if not slugs or not user_id:
        return []
    from app.database import SessionLocal
    from app.services.skill_defaults import INTERNAL_ID_PREFIX, internal_entry
    from app.services.skills import resolve_skills

    ids = {c.get("slug"): c.get("id") for c in catalog or [] if isinstance(c, dict) and c.get("id")}
    wanted = [ids[slug] for slug in slugs if ids.get(slug)]
    # An internal skill (in code, no row: the Video Director) is read from code.
    internal = [e for e in (internal_entry(i) for i in wanted if str(i).startswith(INTERNAL_ID_PREFIX)) if e]
    wanted = [i for i in wanted if not str(i).startswith(INTERNAL_ID_PREFIX)]
    if not wanted:
        return internal
    db = SessionLocal()
    try:
        owner = uuid.UUID(str(user_id))
        rows = resolve_skills(db, owner, wanted)
        return internal + user_entries(db, owner, [r for r in rows if r.auto_apply and not r.always
                                                   and r.kind in APPLIED_KINDS], auto=True)
    finally:
        db.close()


def _auto_slugs(state: Any, node_input: Any) -> list[str]:
    """The router's picks in the catalog that the user did not send as chips."""
    manual = {m.get("slug") for m in _entries(state.get(TURN_SKILLS_KEY))}
    return [s for s in router_picks(state, node_input) if s not in manual]


def _load_auto(state: Any, picked: list[str]) -> list[dict]:
    try:
        return load_picked(state.get("_user_id"), picked, state.get(SKILL_CATALOG_KEY))
    except Exception:
        logger.error("[SKILLS] router-picked skills not loaded %s", picked, exc_info=True)
        return []


#: The router's picks read off the loop before the sync route mapper runs (``(slugs,
#: entries)``, :func:`router_skills_loaded`); :func:`apply_router_skills` takes them for the
#: same slugs, else reads them itself (a direct call, off the turn loop).
_LOADED: ContextVar[Optional[tuple[tuple[str, ...], list[dict]]]] = ContextVar("turn_skills_loaded", default=None)


@asynccontextmanager
async def router_skills_loaded(state: Any, node_input: Any):
    """The router's picked skills read in a thread for the route mapper inside."""
    from app.services.loop_safe_locks import run_off_loop

    picked = _auto_slugs(state, node_input)
    loaded = (tuple(picked), await run_off_loop(_load_auto, state, picked)) if picked else None
    token = _LOADED.set(loaded)
    try:
        yield
    finally:
        _LOADED.reset(token)


def apply_router_skills(state: Any, node_input: Any, route: str) -> None:
    """``route_mapper``: this turn's skills — the manual ones, then those the router picked
    that are in the catalog — and the log of those the route applies."""
    manual = _entries(state.get(TURN_SKILLS_KEY))
    picked = _auto_slugs(state, node_input)
    auto: list[dict] = []
    if picked:
        loaded = _LOADED.get()
        auto = loaded[1] if loaded is not None and loaded[0] == tuple(picked) else _load_auto(state, picked)
        logger.info("[SKILLS] router picked %s", [s["slug"] for s in auto])
    state[ACTIVE_SKILLS_KEY] = merge(manual, auto)
    record_used(state, route_kinds(route))


def named_skills(state: Any) -> list[dict]:
    """The skills this message names outside the catalog or by a typed ``/slug``, one that can't apply with why (``cannot``); none
    where the words choose nothing (``generation_turn.words_choose``)."""
    from app.agents.generation_turn import words_choose

    rows = _entries(state.get(NAMED_SKILLS_KEY)) if state is not None else []
    return [] if not rows or not words_choose(state) else [r for r in rows if r.get("slug")]


def _load_named(state: Any, skill_id: str) -> list[dict]:
    from app.database import SessionLocal
    from app.services.skills import resolve_skills

    db = SessionLocal()
    try:
        owner = uuid.UUID(str(state.get("_user_id")))
        return [{**e, "taken": True} for e in user_entries(db, owner, resolve_skills(db, owner, [skill_id]))]
    except Exception:
        logger.error("[SKILLS] named skill not loaded %s", skill_id, exc_info=True)
        return []
    finally:
        db.close()


def _not_taken(state: Any, name: str) -> str:
    """Why a skill that is neither in the catalog nor named by the message is not taken: "unknown" (none of theirs,
    or the default Fix & Format named without its /slug), "off", "always" (attached to its work already) or
    "not_named" (a skill not used automatically among them)."""
    from app.database import SessionLocal
    from app.models.skill import Skill
    from app.services.post_format import formatter_rows

    db = SessionLocal()
    try:
        owner = uuid.UUID(str(state.get("_user_id")))
        rows = [s for s in db.query(Skill).filter(Skill.user_id == owner) if name in (s.slug, fold_name(s.name))]
        ready = next((s for s in rows if s.enabled), None)
        if not rows or ready in formatter_rows(db, owner):
            return "unknown"
        if ready is None:
            return "off"
        # Not used automatically: only the user's /slug or name applies it, which this message lacks.
        return "always" if ready.always and ready.auto_apply else "not_named"
    except Exception:
        logger.error("[SKILLS] %s not looked up", name, exc_info=True)
        return "unknown"
    finally:
        db.close()


def fold_name(text: Any) -> str:
    return " ".join(str(text or "").casefold().split())


def _take_part(state: Any, name: str, part: str) -> tuple[str, Optional[dict]]:
    """A part of an active skill read for the turn: ``("part", {slug, key, title, text})``, its text joined to the
    skill's entry (:func:`with_parts`) so a writer of the turn reads it too; "no_part" for a key it has not."""
    active = active_skills(state)
    at = next((i for i, s in enumerate(active) if name in (s.get("slug"), fold_name(s.get("name")))), None)
    if at is None:
        return "unavailable", None
    entry = active[at]
    found = next((p for p in skill_parts(entry.get("slug") or "") if p["key"] == part.strip().lower()), None)
    if found is None:
        return "no_part", None
    active[at] = with_parts(entry, [found["key"]])
    state[ACTIVE_SKILLS_KEY] = active
    logger.info("[SKILLS] agent read %s part %s", entry.get("slug"), found["key"])
    return "part", {"slug": entry.get("slug"), "key": found["key"], "title": found["title"], "text": found["text"]}


async def take_skill(state: Any, slug: str, part: str = "") -> tuple[str, Optional[dict]]:
    """The Home agent's pick (``use_skill``): a catalogued skill (by its slug) or one this message names (by slug
    or name) applies from here on in the turn, added after the chips and the ones taken before it,
    logged as the router's are. ``(outcome, entry)``: "taken" with its entry; "active" (it applies already); "full"
    (MAX_TURN_SKILLS apply: refused, where the router's merge would drop it in silence); "unavailable" (turned off
    or deleted meanwhile, or not read); else why not (:func:`_not_taken`).
    Not :func:`apply_router_skills`, which puts its one set of picks in place of any earlier one.
    The turn's entry resets what was taken (``turn_skills_delta``, ``agent_source``). ``part``: a reference part of
    a long default, by its key (:func:`_take_part`; the skill is taken first when it is not yet)."""
    from app.services.loop_safe_locks import run_off_loop

    name = fold_name(str(slug or "").strip().lstrip("/"))
    if name and any(name in (s.get("slug"), fold_name(s.get("name"))) for s in active_skills(state)):
        return _take_part(state, name, part) if part.strip() else ("active", None)
    named = next((n for n in named_skills(state) if name and name in (n["slug"], fold_name(n.get("name")))), None)
    if named is None and any(c["slug"] == name for c in agent_catalog(state)):
        loaded = await run_off_loop(_load_auto, state, [name])
    else:
        if named is None:
            return (await run_off_loop(_not_taken, state, name) if name else "unknown"), None
        # One off at the send may be on by now; none of another kind or past the room is read.
        why = named.get("cannot")
        loaded = await run_off_loop(_load_named, state, named["id"]) if why in (None, "off") else []
        loaded = [e for e in loaded if e.get("kind") in APPLIED_KINDS]
        if not loaded and why:
            return why, None
    if not loaded:
        return "unavailable", None
    # No await from this read to the write: two calls of one step each add to the other's.
    active = active_skills(state)
    if any(s["id"] == loaded[0]["id"] for s in active):
        return "active", None
    if len(active) >= MAX_TURN_SKILLS:
        return "full", None
    state[ACTIVE_SKILLS_KEY] = merge(active, loaded)
    logger.info("[SKILLS] agent took %s", loaded[0]["slug"])
    _log_used(state, [loaded[0]])  # its instructions reach the agent with the tool's answer
    if part.strip():
        outcome, read = _take_part(state, fold_name(loaded[0]["slug"]), part)
        return ("taken", {**loaded[0], "part_read": read}) if outcome == "part" else (outcome, None)
    return "taken", loaded[0]


def route_kinds(route: str) -> tuple[str, ...]:
    """The skill kinds a route's own prompt always carries: an image both, a chat reply
    general. A writer branch (CREATE, EDIT, THREAD_EDIT) logs them where its writer reads
    them (:func:`record_used` from the pipeline); the rest none."""
    if route == "IMAGE":
        return IMAGE_KINDS
    if route in ("CONSULT", "ASSIST"):
        return TEXT_KINDS
    return ()


def writer_skills_apply(norm: Any) -> bool:
    """Whether a create's writers follow this turn's skills: not when the user asked to keep
    their wording or only to add to their post — their words win over a skill."""
    return not (getattr(norm, "keep_wording", False) or getattr(norm, "adds_to_post", False))


def record_used(state: Any, kinds: tuple[str, ...]) -> None:
    """Log the skills this turn applies (bound to its reply by the turn's task id) and
    stamp them used. A second call in one turn adds only skills not logged yet, to the
    same entry."""
    _log_used(state, active_skills(state, kinds) if kinds else [])


def record_format(state: Any, skill: Optional[dict]) -> None:
    """Log the Fix & Format skill a format of this turn runs by (``post_format.UserFormat.skill``; None:
    the built-in rules, nothing), once, as the turn already applies it (a chip) else as an auto one. It
    never joins ``ACTIVE_SKILLS_KEY``: a writer of the same turn does not follow it."""
    if skill:
        _log_used(state, [next((s for s in active_skills(state) if s["id"] == skill["id"]), skill)])


def _log_used(state: Any, skills: list[dict]) -> None:
    from app.agents.shared.constants import TURN_RECORD_KEY

    turn = state.get(TURN_RECORD_KEY) if isinstance(state.get(TURN_RECORD_KEY), dict) else {}
    turn_id = turn.get("task_id")
    log = list(state.get(SKILLS_USED_LOG_KEY) or [])
    at = next((i for i, e in enumerate(log) if turn_id and isinstance(e, dict) and e.get("turn_id") == turn_id), None)
    # With a task id the turn's own entry says what it logged; without one (a stub) the
    # per-turn marker does, and its last entry is this turn's.
    recorded = [] if turn_id else [i for i in state.get(SKILLS_RECORDED_KEY) or [] if isinstance(i, str)]
    if at is None and not turn_id and recorded and log and isinstance(log[-1], dict):
        at = len(log) - 1
    if at is not None:
        recorded += [s.get("id") for s in log[at].get("skills") or [] if isinstance(s, dict)]
    used = [s for s in skills if s["id"] not in recorded]
    if not used:
        return
    refs = [
        {"id": s["id"], "slug": s.get("slug"), "name": s.get("name"), "auto": bool(s.get("auto")),
         **({"source": s["source"]} if s.get("source") else {})}
        for s in used
    ]
    if at is not None:
        log[at] = {**log[at], "skills": [*(log[at].get("skills") or []), *refs]}
    else:
        log.append({"turn_id": turn_id, "skills": refs})
    state[SKILLS_USED_LOG_KEY] = log
    state[SKILLS_RECORDED_KEY] = [*recorded, *(s["id"] for s in used)]
    if turn_id and state.get("_session_id"):
        # State reaches the DB only with a later event: a Stop before it keeps the entry
        # for the rescue's closing line (:func:`with_rescued_entry`).
        from app.agents.tools.in_progress import set_in_progress_skills

        set_in_progress_skills(str(state.get("_session_id")), log[at if at is not None else -1])
    from app.services.loop_safe_locks import run_soon_off_loop

    # Its callers run on the turn loop (the route mapper, the writers' nodes): the stamp goes
    # to a thread, never awaited.
    run_soon_off_loop(_stamp_used, [s["id"] for s in used])
    items = [i for s in used for i in s.get("elements") or []]
    if items:
        from app.services.elements import stamp_used

        run_soon_off_loop(stamp_used, items)


def _stamp_used(ids: list[str]) -> None:
    """``last_used_at`` of the skills a turn applied; a failure is logged, never the turn's."""
    try:
        from app.database import SessionLocal
        from app.services.skills import mark_used

        db = SessionLocal()
        try:
            mark_used(db, ids)
        finally:
            db.close()
    except Exception:
        logger.error("[SKILLS] last_used_at not stamped", exc_info=True)


def with_rescued_entry(state: Any, entry: Any) -> list | None:
    """The stored log with a dead run's mirrored entry (``in_progress.
    get_in_progress_skills``) in its turn's place, for the rescue's delta; None when the
    entry is not this turn's (``TURN_RECORD_KEY.task_id``) or adds nothing."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    turn = state.get(TURN_RECORD_KEY) if isinstance(state.get(TURN_RECORD_KEY), dict) else {}
    turn_id = turn.get("task_id")
    if not turn_id or not isinstance(entry, dict) or entry.get("turn_id") != turn_id or not entry.get("skills"):
        return None
    log = [e for e in state.get(SKILLS_USED_LOG_KEY) or [] if isinstance(e, dict)]
    at = next((i for i, e in enumerate(log) if e.get("turn_id") == turn_id), None)
    if at is None:
        return [*log, entry]
    if log[at] == entry:
        return None
    return [*log[:at], entry, *log[at + 1:]]


def without_turn_entry(state: Any) -> list | None:
    """The stored log without this turn's entry (``TURN_RECORD_KEY.task_id``), for a rescue
    whose turn made nothing; None when it has none."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    turn = state.get(TURN_RECORD_KEY) if isinstance(state.get(TURN_RECORD_KEY), dict) else {}
    turn_id = turn.get("task_id")
    log = [e for e in state.get(SKILLS_USED_LOG_KEY) or [] if isinstance(e, dict)]
    kept = [e for e in log if e.get("turn_id") != turn_id]
    return kept if turn_id and len(kept) < len(log) else None


# ─── the prompts ───────────────────────────────────────────────────────────────
def _skill_tags(skills: list[dict]) -> str:
    """Each skill in its tag, its text unable to close it (``fence.neutral``: a skill an AI
    app saved over MCP is applied unread)."""
    return "\n".join(
        f'<skill name="{html.escape(str(s.get("name") or s.get("slug") or ""))}">\n'
        f'{neutral(s.get("instructions"))}\n</skill>'
        for s in skills
    )


def writer_skills_section(state: Any) -> str:
    """The writer's ``## Skills for this request`` (general skills), or "". The shape the
    plan fixed wins over a skill's: Thread builder in a turn the user asked to keep one post
    ran 5 tries over X's 280."""
    skills = [*active_skills(state, TEXT_KINDS), *always_entries(state, TEXT_KINDS)]
    if not skills:
        return ""
    return (
        "## Skills for this request\n"
        "The user's own saved instructions for this request. Follow them: they win over the default "
        "style and formatting guidance, never over the character limit, the language rule, the facts or "
        "the shape this brief sets (one post or a thread: a skill for a thread gives way in a single post). "
        "How many posts there are and which one stays close to the source are planned already: this brief "
        "says which one you write, so follow what the skill asks of that one and write it alone. "
        "The text you return is published as it is: when a skill asks for several options, variants or "
        "notes, use the best one in the post and leave the others out — never list alternatives in it.\n"
        f"<user-skills>\n{_skill_tags(skills)}\n</user-skills>"
    )


def planner_skills_block(state: Any) -> str:
    """The create planner's view of this turn's skills, or "": a general skill that sets the
    output's shape (Thread builder: a thread) is planned before the writer reads it;
    an image skill is shown apart, only for the shape of a picture the user asked
    for (Quote card: 4:5, the plan's ``image_aspect``), never the text's structure
    (R2-08). Neither decides whether a picture is made: ``media_request`` is the User
    message's alone, and ``create_place`` draws only on its quoted ask (R2-02)."""
    general = [*active_skills(state, TEXT_KINDS), *always_entries(state, TEXT_KINDS)]
    image = [s for s in [*active_skills(state, IMAGE_KINDS), *always_entries(state, ("image",))]
             if s.get("kind") not in TEXT_KINDS]
    if not general and not image:
        return ""
    rule = ("Skills shape only the text and its structure (one post or a thread, parts), never whether a "
            "picture is made: media_request and image_prompt come from the User message alone.")
    out = f"The user's skills for this request (their own saved instructions). {rule}\n"
    if general:
        # A skill weighs as the User message: "3 posts" in it is 3 posts.
        out += ("A general skill weighs as the User message: a number of posts it names is the count "
                "(count, count_explicit=true, count_quote copied from the skill's words), and so are a length "
                "or language it sets. Where the User message says otherwise (\"one post\"), the message wins.\n")
    if general:
        out += f"<user-skills>\n{_skill_tags(general)}\n</user-skills>\n"
    if image:
        out += ("Image skills — only for the shape (image_aspect) of a picture the User message asks for; "
                "never for the text, its structure or whether to draw. A skill that sets words on the picture (a "
                "quote card) takes them from the written post, which code gives the image model: image_prompt "
                "never makes up that line, and names who said it only when the User message does ('quote by "
                f"Seneca' → 'attributed to Seneca'):\n<image-skills>\n{_skill_tags(image)}\n"
                "</image-skills>\n")
    return out + "\n"


#: How a skill weighs, as a conversational agent reads it (the block's, ``use_skill``'s answer's).
SKILL_WEIGHT = (
    "They weigh as the user's message: follow "
    "them in this reply — they win over your default style and format, never over the honesty, safety "
    "and platform rules above. A number of posts, a length, a language or a source a skill sets is "
    "asked: a `*_quote` field may copy the skill's words (\"Write 3 posts\" -> count 3, those words). "
    "With several posts from the user's own text, code keeps post 1 close to it: keep_wording "
    "stays the message's alone. Where the message disagrees with a skill (\"one post\"), "
    "the message wins. Posts asked for several networks (\"for all my socials\") with no number named are one "
    "post for each kind of network, whatever count a skill sets."
)


def _parts_line(entry: dict) -> str:
    """The parts a long default has, for ``use_skill`` with ``part``; "" with none."""
    parts = skill_parts(entry.get("slug") or "")
    if not parts:
        return ""
    rows = "; ".join(f"{p['key']} ({p['when']})" for p in parts)
    return (f"\nIts parts, each loaded by `use_skill` with this skill and `part` when the request needs that topic: "
            f"{rows}.")


def taken_skill_text(*entries: dict) -> str:
    """Taken skills' whole instructions as ``use_skill`` answers them, fenced as every skill's."""
    out = []
    if texts := [e for e in entries if e.get("kind") in TEXT_KINDS]:
        out.append("It applies to this turn now, and the writer follows it too (and a picture or video this turn "
                   f"makes). The user's saved instructions. {SKILL_WEIGHT}\n{_skill_tags(texts)}")
    if pictures := [e for e in entries if e.get("kind") == "image"]:
        out.append("It applies now, to pictures only (code gives it to the image model), never to a post's text:\n"
                   f"{_skill_tags(pictures)}")
    if clips := [e for e in entries if e.get("kind") == "video"]:
        out.append("It applies now, to this turn's AI video only (code gives it to the video's prompt writer with the "
                   f"`video` action), never to a post's text. Plan the clip by it; a whole prompt you write by it goes with "
                   f"prompt_as_is, the writer skipped:\n{_skill_tags(clips)}")
    out += [line for line in (_parts_line(e) for e in entries) if line]
    return "\n".join([*out, FENCE_NOTE]) if out else ""


def part_text(read: dict) -> str:
    """A part ``use_skill`` read, as it answers it."""
    return (f"Part \"{read['title']}\" of {read['slug']}, for this request (a writer of the turn reads it too):\n"
            f"<skill-part name=\"{html.escape(read['slug'])}/{html.escape(read['key'])}\">\n{read['text']}\n</skill-part>")


def chat_skills_block(state: Any, *, taken: bool = True) -> str:
    """The conversational agents' ``<user-skills>`` block for this turn (general skills), or "".
    ``taken`` False (the Home agent's per-turn block): without the skills ``use_skill`` took, whose
    text its answer holds, so the block stays the same on every call of the turn."""
    skills = [s for s in active_skills(state, TEXT_KINDS) if taken or not (s.get("auto") or s.get("taken"))]
    if not skills:
        return ""
    return (
        "## The user's skills for this turn\n"
        f"The user chose these saved instructions for this turn. {SKILL_WEIGHT}\n"
        f"<user-skills>\n{_skill_tags(skills)}\n</user-skills>\n{FENCE_NOTE}\n\n"
    )


def image_planner_block(state: Any, text_plan: bool = False) -> str:
    """The image planner's view of this turn's skills (general and image), or "". ``text_plan``:
    the edit planner's, which also writes the text's operations — an image skill is the picture's
    alone, never an operation's instruction."""
    # The general and image ones attached always too: the model gets them from the worker (``images.jobs``), the
    # plan reads them.
    skills = [*active_skills(state, IMAGE_KINDS), *always_entries(state, IMAGE_KINDS)]
    if not skills:
        return ""
    image_only = [s for s in skills if s.get("kind") not in TEXT_KINDS]
    scope = ("Skills of kind image (" + ", ".join(str(s.get("name") or s.get("slug")) for s in image_only)
             + ") shape only a picture's fields (image_prompt, image_aspect): never an operation's "
             "instruction or the post's text.\n") if text_plan and image_only else ""
    return (
        scope +
        "The user's skills for these pictures (their own saved instructions; code also sends them to the "
        "image model with each prompt, so a prompt need not repeat them): plan by them — the shape they set "
        "(skill_aspect, never aspect) and what each picture shows. A skill that sets words on the picture (a "
        "quote card): code gives the image model the text of the post it goes on, so a prompt never makes up "
        "that line or who said it; it quotes only words the message gives and names an author only when the "
        "message or the post does.\n"
        f"<user-skills>\n{_skill_tags(skills)}\n</user-skills>\n\n"
    )


_IMAGE_GUIDANCE_HEAD = "\n\nFollow these style instructions from the user's saved skills:\n"


def image_guidance(state: Any) -> str:
    """What the image model gets after the prompt: this turn's general and image skills,
    labelled, within IMAGE_GUIDANCE_MAX; "" with none. A long one never pushes another out:
    every skill logged as used reaches the model, a short one whole and the
    long ones sharing what is left (R2-09, :func:`_fair_caps`)."""
    skills = active_skills(state, IMAGE_KINDS)
    if not skills:
        return ""
    lines = [f"- {s.get('name')}: {' '.join(str(s.get('instructions') or '').split())}" for s in skills]
    budget = IMAGE_GUIDANCE_MAX - len(_IMAGE_GUIDANCE_HEAD) - (len(lines) - 1)  # the newlines between
    caps = _fair_caps([len(line) for line in lines], budget)
    return _IMAGE_GUIDANCE_HEAD + "\n".join(line[:cap] for line, cap in zip(lines, caps))


#: The most of a post's text the image model gets beside the skills (:func:`with_post_words`).
POST_WORDS_MAX = 3000


def with_post_words(guidance: str, words: str) -> str:
    """``guidance`` with the text of the post the picture is for, so a skill that sets words on
    the picture (Quote card) takes them from that post instead of making them up;
    ``guidance`` as is with no skills or no post text."""
    body = neutral(words)[:POST_WORDS_MAX]
    if not guidance or not body:
        return guidance
    return (
        f"{guidance}\n\nThe post this picture is for. Words a skill above sets on the picture come from the "
        "prompt when it gives them, else from this post, exactly as written; never make up a line or a name:\n"
        f"<post>\n{body}\n</post>"
    )


def _fair_caps(lengths: list[int], budget: int) -> list[int]:
    """Each length's cap within ``budget``: shortest first, each takes all it needs up to an
    even share of what is still left, so the short ones stay whole and only the long ones
    are cut, to an equal share of the rest."""
    caps = [0] * len(lengths)
    left = max(budget, 0)
    order = sorted(range(len(lengths)), key=lambda i: lengths[i])
    for done, i in enumerate(order):
        caps[i] = min(lengths[i], left // (len(order) - done))
        left -= caps[i]
    return caps

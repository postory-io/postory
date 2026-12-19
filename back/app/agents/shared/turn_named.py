"""Which saved items a turn's message named by command: the elements it typed as
``@slug`` (``$`` before) and the user's skills it typed as ``/slug``.

The turn reads a message with each ``@slug``'s text in its place and a chosen skill's ``/slug`` cut out
(``sessions/chat.build_turn_state_delta``), so "change @x to @y" or "delete /hook" no longer says which
one. ``TURN_NAMED_KEY`` keeps it, written every turn (``sessions/turn_skills.turn_named``): the message
as typed and each item's id, slug and name. The router, the conversational agents and the manage planner
read it (:func:`named_block`, :func:`router_named_block`). A settings change lands only on an item the
message named, when it named one (:func:`named_instead`), under a command it typed for that kind
(:func:`other_command`); changes of some of the named items alone are planned again once, told of the rest
(:func:`left_out`). A command no saved item has is not listed.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

import regex

from app.agents.shared.fence import fence
from app.services.at_tokens import OPENERS, token_slugs

TURN_NAMED_KEY = "_turn_named"
ELEMENT, SKILL = "element", "skill"
#: The sigil a kind's command starts with, and what the kind is called.
SIGILS = {ELEMENT: "@", SKILL: "/"}
_WORDS = {ELEMENT: "element", SKILL: "skill"}
#: A longer message is not repeated as typed: the list alone names its items.
TYPED_MAX = 1200
_OPS = {"save_element": ELEMENT, "delete_element": ELEMENT, "save_skill": SKILL, "delete_skill": SKILL}
_LEAD = rf"(?:^|[\s{regex.escape(OPENERS)}])"
#: A skill's ``/slug`` as a message names it, by ``@slug``'s rule (``at_tokens``): "/hook;" is /hook; a path, a
#: file or a longer word is none. What a turn applies and cuts is the chip's stricter rule (``turn_skills``).
_SKILL_TOKEN = regex.compile(
    rf"{_LEAD}/([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)(?![\p{{L}}\p{{N}}\p{{M}}_/]|[-.][A-Za-z0-9])")
#: Anything typed as a command, one no item may have too ("@123bad").
_TYPED = regex.compile(rf"{_LEAD}([@/])([\p{{L}}\p{{N}}\p{{M}}_-]+)")


def _named(state: Any) -> dict:
    named = state.get(TURN_NAMED_KEY) if state is not None else None
    return named if isinstance(named, dict) else {}


def _entries(state: Any, kind: str) -> list[dict]:
    rows = _named(state).get(kind)
    return [r for r in rows if isinstance(r, dict) and r.get("slug")] if isinstance(rows, list) else []


def typed_message(state: Any) -> str:
    """The message as the user typed it, when it named a saved item; else ""."""
    return str(_named(state).get("typed") or "")


def _lines(state: Any) -> list[str]:
    out = []
    for kind in (ELEMENT, SKILL):
        for row in _entries(state, kind):
            name = " ".join(str(row.get("name") or "").split()).replace('"', "'")
            out.append(f"{SIGILS[kind]}{row['slug']} = {_WORDS[kind]} \"{name}\"")
    return out


def named_block(state: Any) -> str:
    """The conversational agents' and the manage planner's block, or "" when the message named none."""
    lines = _lines(state)
    if not lines:
        return ""
    typed = typed_message(state)
    as_typed = fence("typed-message", typed) if len(typed) <= TYPED_MAX else ""
    said = f"As the user typed it:\n{as_typed}\n" if as_typed else ""
    return (
        "## Saved items this message names\n"
        "The message you read has an @name's saved text in its place and may have a /command cut out. "
        f"{said}{fence('named-items', chr(10).join(lines))}\n"
        "A request to change, rename, delete or describe one is about that item alone: its slug is the element or "
        "skill, never another item's, and a skill the request is about is not followed. Several in one message: one "
        "action or operation for each, with its own item and its own new command (@ for an element, / for a "
        "skill, one turned off too); none is left out, and one that can't be done is said by its command. A command "
        "that is not listed is "
        "no saved item: a new name they ask for, or plain text. A post's text and brief come from the message you "
        "read, never with these commands.\n\n"
    )


def router_named_block(state: Any) -> str:
    """The intent router's line, or ""."""
    lines = _lines(state)
    if not lines:
        return ""
    return (
        "SAVED ITEMS THE COMMAND NAMES (in the command below an @name reads as its saved text and a /command may be "
        f"cut out): {'; '.join(lines)}. To change, rename or delete the item itself is MANAGE, never about a post.\n"
    )


def _ref(kind: str, value: Any) -> str:
    return str(value or "").strip().lstrip(SIGILS[kind]).lower()


def named_instead(state: Any, kind: str, ref: Any, new_slug: Any = "") -> list[str]:
    """The commands of ``kind`` the message named, when ``ref`` (an id or slug) is none of them: the change is
    refused. [] when it may go on: a new item, one the message named, or a message that named none (the new
    command it asks for aside)."""
    rows, wanted = _entries(state, kind), _ref(kind, ref)
    if not wanted or any(wanted in (str(r["slug"]).lower(), str(r.get("id") or "").lower()) for r in rows):
        return []
    new = _ref(kind, new_slug)
    return [f"{SIGILS[kind]}{r['slug']}" for r in rows if str(r["slug"]).lower() != new]


def skill_slugs(text: str) -> list[str]:
    """The slugs ``text`` names by ``/slug``, lowercase, in order, each once (a skill or not)."""
    return list(dict.fromkeys(m.group(1).lower() for m in _SKILL_TOKEN.finditer(text or "")))


def other_command(state: Any, kind: str, new_slug: Any) -> bool:
    """``new_slug`` is a command the message typed for something else: with the other kind's sigil alone, or
    none of those typed with its own when a new one was. A message that typed no new command (its name in
    words, a later "yes") goes on."""
    new = _ref(kind, new_slug)
    if not new:
        return False
    typed = typed_message(state) or str((state.get("_turn_message") if state is not None else "") or "")
    commands: dict[str, set] = {sigil: set() for sigil in SIGILS.values()}
    for match in _TYPED.finditer(typed):
        commands[match.group(1)].add(match.group(2).lower())
    if new in commands[SIGILS[kind]]:
        return False
    if any(new in slugs for slugs in commands.values()):
        return True
    saved = {str(r["slug"]).lower() for r in _entries(state, kind)}
    return bool(set(token_slugs(typed) if kind == ELEMENT else skill_slugs(typed)) - saved)


def command_of(state: Any, kind: str, ref: Any) -> str:
    """The command to call ``ref`` (an id or slug) by."""
    wanted = _ref(kind, ref)
    hit = next((r for r in _entries(state, kind) if str(r.get("id") or "").lower() == wanted), None)
    return f"{SIGILS[kind]}{hit['slug'] if hit else wanted}"


def change_of(name: str, op: Any) -> Optional[tuple[str, str, str]]:
    """``(kind, ref, new_slug)`` of a Elements or skill op (a plan's or a batch's), else None."""
    kind = _OPS.get(name)
    return (kind, op.element if kind == ELEMENT else op.skill, op.new_slug) if kind else None


def left_out(state: Any, changes: Iterable[Optional[tuple[str, str, str]]]) -> list[str]:
    """The commands of the named items none of ``changes`` is about, when some change is of one: forgotten or
    only used, which the model that reads the words tells (asked once, never decided here)."""
    made = [c for c in changes if c]
    held = {(kind, _ref(kind, value)) for kind, ref, new in made for value in (ref, new)}
    return [f"{SIGILS[kind]}{row['slug']}" for kind in (ELEMENT, SKILL) for row in _entries(state, kind)
            if made and not {(kind, str(row["slug"]).lower()), (kind, str(row.get("id") or "").lower())} & held]

"""A title and tags for the networks whose posts carry them.

A network's post type may hold a title in its settings (``PostType.title_field``:
YouTube's video, a Pin) and its settings may take tags (a field drawn as the
``tags`` widget: YouTube). When a new post goes to such an account, the main
writer's brief asks for a ``title`` (and ``tags`` where one of them takes tags) —
never otherwise, so an X, Threads, Bluesky or LinkedIn post's brief is unchanged —
and code stores them in ``per_connection_settings[<account>]`` beside ``target`` and
``parts_override``, the main account's entry too, so the composer opens with them
filled. The post's text stays the description.

Every fact comes from the provider contract: the title's
length from its settings schema, the fit from its settings model — a title too long is
cut at a word, a tag the model refuses is dropped, tags past the network's total are
dropped from the end; what still fails is left out, never the turn. Only the title and
tags are the AI's: privacy, audience, category, board and link stay the user's.

A version written for such a network (``versions.build_versions``: a new post's extra
account, an edit's re-adaptation, a copy made for that network) is asked the same; its
title goes to its accounts that hold none, and the main writer's fills any account still
without one. An edit of a post sets none: a title it holds stays (the user may have typed it
in the composer), one it lacks stays unset — only a language change or the
planner's structured ask retitles it (below).

Every other writer of the settings map (undo, moves, copies, the composer's own save)
carries an entry's other keys; the Formatter and the in-modal edit change text alone.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Optional

from app.services.networks.registry import PROVIDERS
from app.services.networks.settings_models import NetworkSettingsInvalid

logger = logging.getLogger(__name__)

#: The key ``post_runs`` carries the writer's raw title and tags under, from the write
#: to ``versions.add_network_versions`` (popped there, never said to the user).
TITLE_KEY = "_title_copy"

#: How many tags the brief asks for; the network's own total cap is applied by its model.
TAGS_ASKED = "5-15"


@dataclass(frozen=True)
class TitleRule:
    """What one network's post carries: its title's settings key and length, and its
    tags' settings key (None where it takes no tags)."""

    platform: str
    field: str
    max_chars: Optional[int]
    tags_field: Optional[str]


def _max_length(schema: Mapping[str, Any]) -> Optional[int]:
    """A string field's ``maxLength``, an optional one's (``anyOf``) too."""
    if isinstance(schema.get("maxLength"), int):
        return schema["maxLength"]
    for option in schema.get("anyOf") or []:
        if isinstance(option, Mapping) and isinstance(option.get("maxLength"), int):
            return option["maxLength"]
    return None


def title_rule(platform: Optional[str]) -> Optional[TitleRule]:
    """The network's title rule, or None when its posts carry no title."""
    provider = PROVIDERS.get(platform or "")
    if provider is None:
        return None
    field = next((t.title_field for t in provider.post_types() if t.title_field), None)
    if not field:
        return None
    properties = provider.settings_schema().get("properties") or {}
    tags_field = next((key for key, schema in properties.items()
                       if isinstance(schema, Mapping) and schema.get("x-postory-widget") == "tags"), None)
    return TitleRule(provider.platform, field, _max_length(properties.get(field) or {}), tags_field)


def title_keys(platform: Optional[str]) -> set[str]:
    """The settings keys the writer fills on that network (its title, its tags), or none."""
    rule = title_rule(platform)
    return {k for k in (rule.field, rule.tags_field) if k} if rule else set()


def rules_for(platforms: Iterable[Optional[str]]) -> list[TitleRule]:
    """One rule per distinct network among ``platforms`` whose posts carry a title."""
    rules: dict[str, TitleRule] = {}
    for platform in platforms:
        rule = title_rule(platform)
        if rule is not None and rule.platform not in rules:
            rules[rule.platform] = rule
    return list(rules.values())


def title_accounts(state: Any) -> list[tuple[str, Optional[str], Any]]:
    """The accounts a new post of this turn goes to, its own first: the chat's, or those
    of the network the user named (``destination_account.version_accounts``) — and the
    picked account there when the chat does not hold it (the post is on it, no version)."""
    from app.agents.graph.pipeline.destination_account import _pick, version_accounts
    from app.agents.graph.pipeline.versions import chat_accounts

    accounts = version_accounts(state, chat_accounts(state))
    pick = _pick(state)
    if pick and pick.get("id") and str(pick["id"]) not in {str(a[0]) for a in accounts}:
        accounts = [(str(pick["id"]), pick.get("platform"), pick.get("context") or {}), *accounts]
    return accounts


def post_title_rules(state: Any) -> list[TitleRule]:
    """The title rules of the accounts a new post of this turn goes to (:func:`title_accounts`)."""
    return rules_for(platform for _id, platform, _ctx in title_accounts(state))


def edited_post_title_rules(state: Any, post: Mapping[str, Any]) -> list[TitleRule]:
    """The title rules of the accounts ``post`` goes to (``post_accounts.post_accounts``): an
    edit of it, or a translation copy, is asked for a title when one of them carries one."""
    from app.agents.graph.pipeline.post_accounts import post_accounts

    return rules_for(platform for _id, platform, _ctx in post_accounts(state, dict(post), contexts=False))


async def own_text_title(ctx: Any, slug: str, brief: Any, index: int) -> dict[str, Any]:
    """The title and tags of a new post whose text is the user's, saved by code: the writer's, from
    the post's own brief, its text unread; {} on no such network (no writer runs) or with no answer."""
    import asyncio

    from app.agents.graph.pipeline.writers import run_writer_attempt

    if not await asyncio.to_thread(post_title_rules, ctx.state):
        return {}
    for attempt in (1, 2):
        try:
            copy = title_copy(await run_writer_attempt(ctx, slug, brief, f"post{index}-title{attempt}"))
        except Exception:  # provider error strings never reach the chat: logged only
            logger.exception("[GRAPH:titles] title writer failed (post %d, attempt %d)", index, attempt)
            continue
        if copy:
            return copy
    return {}


#: On a staged edit: its title and tags replace the post's (the post changed language).
RETITLE_KEY = "_retitle"


def retitle_on_new_language(state: Any, post: Mapping[str, Any], post_id: str, out: Any,
                            content: str, parts: Optional[list[str]], asked: str = "none") -> bool:
    """An edit of the post itself whose writer says it wrote another language than the post's
    (``WriterOutput.language`` against the post's stamp — structured, never the message's
    words): the staged update carries the writer's title and tags to replace the
    post's, and the new language's stamp. Every other edit keeps the title. True when marked."""
    from app.agents.tools.post_language import LANGUAGE_KEY, clean_language, language_stamp, post_language

    old = post_language(post) or clean_language(post.get(LANGUAGE_KEY))
    new = clean_language(getattr(out, "language", None))
    key = f"_pending_update:{post_id}"
    update = state.get(key)
    relanguaged = bool(old and new and old.casefold() != new.casefold())
    # The planner's structured ask (``EditOperation.title_tags``) takes only what it names.
    copy = title_copy(out) if relanguaged else asked_copy(out, asked)
    if not (copy and isinstance(update, dict)):
        return False
    state[key] = {**update, **copy, RETITLE_KEY: True,
                  **(language_stamp(content, new, parts) if relanguaged else {})}
    logger.info("[GRAPH:titles] post %s: %s, its title follows", post_id,
                f"{old} -> {new}" if relanguaged else f"{asked} asked")
    return True


#: Said when a title edit's post goes to no network whose posts carry a title.
def no_title_reason() -> str:
    names = [_name(p) for p in PROVIDERS if title_rule(p) is not None]
    return (f"this post goes to no account whose posts carry a title ({', '.join(names)}): add one of those "
            "accounts to it first.")


async def run_retitle(ctx: Any, op: Any, post: Mapping[str, Any], slug: str, index: int) -> dict[str, Any]:
    """An edit of the post's title and/or tags alone (``EditOperation.op == "retitle"``): the
    writer gets the post and its current title and tags and returns new ones; the text stays.
    Staged as the post's update (its history keeps the old title; no version is re-adapted)
    and stored by :func:`apply_staged_titles`, replacing the old ones. Works whatever media
    the post holds: a video is attached later in the composer."""
    import asyncio

    from app.agents.graph.pipeline.network_edit import NO_VERSION, VERSIONS_KEPT_KEY
    from app.agents.graph.pipeline.writers import run_writer_attempt
    from app.agents.tools.post_core import persist_post_update

    state = ctx.state
    rules = await asyncio.to_thread(edited_post_title_rules, state, post)
    if not rules:
        # Guidance (what would give the post a title), said as a plain answer, never "Failed:"
        # (the edit finalize's guidance, as a missing network version's).
        return {"success": False, "reason": no_title_reason(), "failure_kind": NO_VERSION}
    asked = op.title_tags if op.title_tags != "none" else "title"
    want_title, want_tags = asked in ("title", "both"), asked in ("tags", "both")
    if want_tags and not want_title and not any(rule.tags_field for rule in rules):
        return {"success": False, "reason": f"{_names(rules)} takes no tags.", "failure_kind": NO_VERSION}
    text = "\n\n".join(p for p in post.get("parts") or [] if p) or str(post.get("post") or "")
    current = "\n".join(line.strip() for line in await asyncio.to_thread(title_lines, state, post))
    brief = "\n".join([
        f"Rewrite this post's {' and '.join(w for w, on in (('title', want_title), ('tags', want_tags)) if on)} "
        "as the creator asks. Never change the post.",
        "", "## The request", str(op.instruction or ""),
        "", "## The post (for what it is about; its language is the title's)", text,
        "", "## Its current title and tags", current or "none",
        "", title_brief_section(rules, title=want_title, tags=want_tags,
                                text_rule='- Return "text": "" and "parts": null: the post is not changed.'),
    ])
    copy: dict[str, Any] = {}
    for attempt in (1, 2):
        try:
            out = await run_writer_attempt(ctx, slug, brief, f"retitle{index}-try{attempt}", brief_only=True)
        except Exception:  # provider error strings never reach the chat: logged only
            logger.exception("[GRAPH:titles] retitle writer failed (op %d, attempt %d)", index, attempt)
            out = None
        copy = asked_copy(out, asked)
        if copy:
            break
        brief += "\n\n## PREVIOUS ATTEMPT REJECTED\nReturn the JSON object with the new " + (
            '"title"' if want_title else '"tags"') + "."
    if not copy:
        return {"success": False, "reason": "the AI model returned no new title."}
    post_id = str(post.get("id"))
    key = f"_pending_update:{post_id}"
    update = state.get(key)
    if not isinstance(update, dict):  # a title-only change: the text as it is, no version re-adapted
        update = {**persist_post_update(state, post_id, str(post.get("post") or ""), post.get("parts") or None),
                  VERSIONS_KEPT_KEY: True}
    state[key] = {**update, **copy, RETITLE_KEY: True}
    logger.info("[GRAPH:titles] post %s: new %s staged", post_id, asked)
    return {"success": True, "kind": "updated", "post_id": post_id}


async def apply_staged_titles(state: Any, keys: Iterable[str]) -> None:
    """Each staged post among ``keys`` that carries its writer's title (:data:`TITLE_KEY`) —
    a translation copy (``_pending_post:``), an edit that changed the post's language
    (``_pending_update:``, :data:`RETITLE_KEY`) — gets it on the accounts the post goes to,
    its only account too. A copy never takes it over a title a version wrote; a language
    change replaces the old one. Runs after the versions (``edit_versions``)."""
    import asyncio

    from app.agents.graph.pipeline.post_accounts import post_accounts

    board = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, dict)}
    for key in keys:
        staged = state.get(key)
        if not isinstance(staged, dict) or TITLE_KEY not in staged:
            continue
        staged = dict(staged)
        copy = staged.pop(TITLE_KEY)
        retitle = bool(staged.pop(RETITLE_KEY, False))
        post = board.get(str(staged.get("post_id"))) if retitle else staged
        if post is not None:
            accounts = await asyncio.to_thread(post_accounts, state, dict(post), False)
            base = staged.get("per_connection_settings", post.get("per_connection_settings"))
            settings = apply_titles(base, accounts, copy, keep=not retitle)
            if settings:
                staged["per_connection_settings"] = settings
        state[key] = staged  # re-assigned: the state delta carries it


def _name(platform: str) -> str:
    """The network's name in a sentence ("YouTube"): the registry's own, a preview network's too."""
    provider = PROVIDERS.get(platform)
    return provider.network_name if provider is not None else platform


def _names(rules: list[TitleRule]) -> str:
    names = [_name(rule.platform) for rule in rules]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"


def title_brief_section(rules: list[TitleRule], *, title: bool = True, tags: bool = True,
                        text_rule: str = "- `text` stays the post itself.") -> str:
    """The writer's title (and tags) ask for these networks; '' for none. ``title`` /
    ``tags`` False: that one is not asked (a request for new tags alone)."""
    tagged = [rule for rule in rules if rule.tags_field] if tags else []
    if not rules or not (title or tagged):
        return ""
    limits = [rule.max_chars for rule in rules if rule.max_chars]
    limit = f", at most {min(limits)} characters" if limits else ""
    lines = ["## " + " and ".join(w for w, on in (("Title", title), ("tags" if title else "Tags", tagged)) if on),
             f"On {_names(rules)} this post carries a title."]
    if title:
        lines.append(f"- Also return \"title\": one line naming what the post is about{limit}, in the language of "
                     "the text you return — no hashtags, no quotes around it, never the post's first line word "
                     "for word.")
    if tagged:
        lines.append(f"- Also return \"tags\": a list of {TAGS_ASKED} search keywords for {_names(tagged)} "
                     "(one to three words each, in the language of the text you return, no \"#\").")
    lines.append(text_rule)
    return "\n".join(lines)


def asked_copy(out: Any, asked: str) -> dict[str, Any]:
    """The writer's title and tags limited to what the user asked to rewrite (``EditOperation.
    title_tags``: title, tags or both), as :func:`title_copy` gives them; {} when none came."""
    title = getattr(out, "title", None) if asked in ("title", "both") else None
    tags = getattr(out, "tags", None) if asked in ("tags", "both") else None
    return title_copy(SimpleNamespace(title=title, tags=tags))


def title_lines(state: Any, post: Mapping[str, Any]) -> list[str]:
    """The post's title and tags on each network whose post carries one, for a planner's or
    the consultant's view of the post (``summaries.build_posts_summary``): "none yet" when
    unset, so no reply says the post has no title. [] for a post on no such network."""
    from app.agents.graph.pipeline.post_accounts import post_accounts

    try:
        accounts = post_accounts(state, dict(post), contexts=False)
    except Exception:  # noqa: BLE001 — a view line, never a failed turn
        logger.warning("[GRAPH:titles] accounts of post %s unread", post.get("id"), exc_info=True)
        return []
    settings = post.get("per_connection_settings") or {}
    lines: list[str] = []
    for account_id, platform, _ctx in accounts:
        rule = title_rule(platform)
        if rule is None:
            continue
        entry = settings.get(str(account_id)) or {}
        title = entry.get(rule.field)
        line = f"    {_name(rule.platform)} title: " + (f'"{title}"' if title else "none yet")
        if rule.tags_field:
            tags = entry.get(rule.tags_field) or []
            line += "; tags: " + (", ".join(tags) if tags else "none yet")
        if line not in lines:
            lines.append(line)
    return lines


def kept_title_section(state: Any, post: Mapping[str, Any]) -> str:
    """For an edit nobody asked to retitle: the title and tags the post already holds. A writer that never saw
    them made up a new title when a translation of the text replaced the user's own English one.
    '' when the post holds neither."""
    keys = {"title", "tags"}
    if not any(entry.get(k) for entry in (post.get("per_connection_settings") or {}).values() if entry for k in keys):
        return ""
    return "\n".join([
        "## The title and tags it has now",
        *title_lines(state, post),
        "- They are the creator's. A title or tags already in the language of the text you return come back word "
        "for word; one in another language you translate, keeping its meaning. Never a new one.",
    ])


def title_copy(out: Any) -> dict[str, Any]:
    """``{TITLE_KEY: {"title", "tags"}}`` for a result dict when the writer returned
    either, else {} — the raw copy; each network's fit is made when it is stored."""
    title, tags = getattr(out, "title", None), getattr(out, "tags", None)
    if not title and not tags:
        return {}
    return {TITLE_KEY: {"title": title, "tags": list(tags or [])}}


def _refused(rule: TitleRule, values: Mapping[str, Any], field: str) -> bool:
    """Whether the network's settings model refuses ``values`` at ``field`` (or as a
    whole: a total over its cap) — another field's own requirement is not this one's."""
    provider = PROVIDERS[rule.platform]
    try:
        provider.validate_settings(values)
    except NetworkSettingsInvalid as exc:
        return any(err["field"].split(".")[0] in (field, "__root__") for err in exc.errors)
    return False


def _plain(value: str) -> str:
    """One line with no angle brackets (a tag in a title is markup to a network)."""
    return " ".join(value.replace("<", " ").replace(">", " ").split())


def fit_title(rule: TitleRule, value: Any) -> Optional[str]:
    """The title as the network takes it: one line, quotes off, cut at a word to its
    length; None when blank or still refused by its model."""
    if not isinstance(value, str):
        return None
    title = _plain(value).strip(" \"'“”«»").lstrip("#").strip()
    if rule.max_chars and len(title) > rule.max_chars:
        cut = title[: rule.max_chars + 1]
        cut = cut.rsplit(" ", 1)[0] if " " in cut else title[: rule.max_chars]
        title = cut.rstrip(" ,;:–—-")
    if not title or _refused(rule, {rule.field: title}, rule.field):
        return None
    return title


def fit_tags(rule: TitleRule, value: Any) -> list[str]:
    """The tags as the network takes them: each one its model refuses dropped, then
    the last ones until the whole list fits (a total cap); [] where it takes none."""
    if not rule.tags_field or not isinstance(value, list):
        return []
    tags = list(dict.fromkeys(t for t in (_plain(v).lstrip("#").strip() for v in value if isinstance(v, str)) if t))
    tags = [t for t in tags if not _refused(rule, {rule.tags_field: [t]}, rule.tags_field)]
    while tags and _refused(rule, {rule.tags_field: tags}, rule.tags_field):
        tags.pop()
    return tags


def apply_titles(
    settings: Optional[Mapping[str, Any]],
    accounts: Iterable[tuple[str, Optional[str], Any]],
    copy: Optional[Mapping[str, Any]],
    *,
    keep: bool = False,
) -> dict[str, Any]:
    """``settings`` with the writer's title and tags on each account whose network's
    post carries a title, fitted to that network; every other key of an entry, and
    every other account, as it was. No marker is added: the first account is the
    post's own (``retarget_settings`` marks the others). ``keep``: an account that
    already holds a title keeps its title and tags (its own version wrote them)."""
    merged = {str(key): dict(value or {}) for key, value in (settings or {}).items()}
    if not copy:
        return merged
    for account_id, platform, _context in accounts:
        rule = title_rule(platform)
        if rule is None:
            continue
        entry = merged.get(str(account_id)) or {}
        if keep and entry.get(rule.field):
            continue
        title = fit_title(rule, copy.get("title"))
        tags = fit_tags(rule, copy.get("tags"))
        if title:
            entry[rule.field] = title
        if tags:
            entry[rule.tags_field] = tags
        if entry:
            merged[str(account_id)] = entry
        logger.info("[GRAPH:titles] %s account %s: title %s, %d tag(s)",
                    rule.platform, account_id, "set" if title else "none", len(tags))
    return merged

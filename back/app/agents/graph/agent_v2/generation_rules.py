"""What a ``generate_post`` request may do, and how its caller's fields bind the agent's batch (
Architecture 4). Only on a turn with a post generation (``agents/generation_turn``):
the user's own turns, in that chat too, and a feed item's never meet this module.

**Fields** (:func:`bind`, before the batch's checks): field > words > Postory default. The settings' readers
take a field by themselves; here an action's own value for the same thing goes out of the way, and one the
field beat is a warning for the answer. ``image`` asks for one per new post,
in words or not; ``count`` and ``web_search`` bind.

**Acts** (:func:`refusals`): a create that replaces nothing; an edit, thread, image or media change, and the set-up, of a
draft this run or its ``reply_to`` chain made (:func:`load_scope`: their receipts, still drafts); saving and scheduling of
this run's own new posts. Checked with the batch (``apply_tool``) and again as each action runs (``executor``), the
board's own state read anew; each write checks the draft under its lock (``post_generation_receipts.begin``). Reads stay;
a tool with an effect or a price of its own outside the batch does not run (:func:`guard_tool`).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from app.agents.generation_turn import (
    asks_image, field_image, field_of, fields, generation_id, may_schedule, no_ai_images, warn,
)
from app.agents.graph.agent_v2.actions import (
    CreateAction, EditAction, ImageAction, ImageAsk, ManageAction, MediaAction, ScheduleAction, ThreadAction,
)
from app.agents.shared.turn_skills import named_skills

logger = logging.getLogger(__name__)

#: Schedule ops that change a draft's set-up, never when it goes out.
SETUP_OPS = ("set_accounts", "set_settings", "use_shared_text", "fix_issues")
#: Schedule ops that queue a post.
SCHEDULING_OPS = ("schedule", "next_slot")
#: Its tools: reads, what it applies, and the batch. Any other is refused (:func:`guard_tool`).
TOOLS = frozenset({
    "apply_actions", "use_skill", "web_search", "read_link", "look_at_photo", "watch_video", "read_document", "get_my_posts",
    "get_calendar", "get_free_slots", "get_post_setup", "get_my_settings", "get_postory_help", "find_calendar_posts",
})
REFUSED_LINE = "That can't be done in this request: it only writes posts and changes its own drafts."

Warning = tuple[str, str, Any, Any]


# --------------------------------------------------------------------------- #
# Fields
# --------------------------------------------------------------------------- #
class _Binder:
    """One batch's binding: its errors and what its warnings will say once it is accepted."""

    def __init__(self, state: Any, actions: list, last: bool):
        self.state, self.actions, self.last = state, actions, last
        self.errors: list[dict] = []
        self.warnings: list[Warning] = []

    def beaten(self, name: str, words: Any, used: Any = None) -> None:
        """The action, as the message asked, names ``words`` for what field ``name`` set otherwise."""
        used = field_of(self.state, name) if used is None else used
        if words != used:
            self.warnings.append(("field_over_words", name, used, words))

    def model(self, action: Any) -> None:
        from app.agents.graph.agent_v2.named_settings import text_model, writer_writes_parts

        wanted = field_of(self.state, "model")
        if not wanted:
            return
        if named := action.model.strip():
            self.beaten("model", text_model(named) or named)
            action.model = ""
        if isinstance(action, ThreadAction):
            unwritten = not writer_writes_parts(action) and any(
                op.op in ("add", "edit", "merge") and not op.their_words for op in action.ops)
        else:
            unwritten = (isinstance(action, CreateAction) and action.source == "format"
                         or isinstance(action, EditAction) and action.mode == "format")
        if unwritten:  # its text is the chat's own, or only fixed and laid out
            self.warnings.append(("model_not_used", "model", wanted, None))

    def post_type(self, action: CreateAction) -> None:
        from app.services.post_formats import resolve_format

        wanted = field_of(self.state, "post_type")
        if not wanted:
            return
        if named := action.post_type.strip():
            card = resolve_format(named.casefold())
            self.beaten("post_type", card.slug if card else named)
            action.post_type = ""
        card = resolve_format(wanted)
        if card is not None and card.is_thread:
            if action.single_post:
                self.beaten("post_type", "single_post")
                action.single_post = False
        elif action.thread_parts is not None:
            action.thread_parts = None

    def language(self, action: Any) -> None:
        wanted = field_of(self.state, "language")
        if not wanted:
            return
        name = str(wanted.get("name") or "")
        if (said := action.language.strip()) and said.casefold() != name.casefold():
            self.beaten("language", said, name)
        rewritten = isinstance(action, EditAction) and action.instruction.strip() and action.mode not in ("replace", "format")
        action.language = name if rewritten or (
            isinstance(action, EditAction) and action.mode == "translate") else ""

    def length(self, action: Any) -> None:
        cap = field_of(self.state, "max_chars")
        if cap is None:
            return
        if action.char_limit is not None and action.char_limit != cap:
            self.beaten("max_chars", action.char_limit)
        if isinstance(action, CreateAction):
            action.char_limit = None
            if action.char_target is not None and action.char_target > cap:
                self.beaten("max_chars", action.char_target)
                action.char_target = None
        elif isinstance(action, ThreadAction):
            if action.char_limit is not None:
                action.char_limit = cap
        elif action.instruction.strip() and action.mode in ("polish", "rewrite", "translate"):
            action.char_limit, action.char_limit_max = cap, True
            action.length, action.length_percent = "", 0

    def count(self, creates: list[tuple[int, CreateAction]]) -> None:
        from app.agents.graph.agent_v2.validate import error

        wanted = field_of(self.state, "count")
        if wanted is None or not creates:
            return
        # One post for all networks is one create per kind of network they need: the count binds
        # each such group of creates, not their sum.
        groups = self.media_groups(creates)
        if len(groups) > 1:
            for group in groups:
                self.count(group)
            return
        total = sum(max(1, a.count) for _n, a in creates)
        if total == wanted:
            return
        for _n, action in creates:
            if action.count > 1:
                self.beaten("count", total)
        n, last = creates[-1]
        own = wanted - (total - max(1, last.count))
        if own < 1 or last.source == "format":
            self.errors.append(error(n, "count", "count_is_set", total=wanted))
            return
        last.count = own
        last.angles, last.post_topics = last.angles[:own], last.post_topics[:own]
        last.photos_each = last.photos_each and len(last.photos) == own

    def media_groups(self, creates: list[tuple[int, CreateAction]]) -> list[list[tuple[int, CreateAction]]]:
        """``creates`` by the kind of network each names (text, picture, video; Pinterest's Pin apart) when every
        create names networks of one kind and they are not all one kind; else one list of all."""
        from app.agents.graph.pipeline.network_groups import by_group, is_pin

        keys = []
        for _n, action in creates:
            groups = by_group(action.networks)
            if len(groups) != 1:
                return [creates]
            group, platforms = next(iter(groups.items()))
            keys.append((group, all(is_pin(p) for p in platforms)))
        if len(set(keys)) < 2:
            return [creates]
        return [[c for c, k in zip(creates, keys) if k == key] for key in dict.fromkeys(keys)]

    def image(self, creates: list[tuple[int, CreateAction]]) -> None:
        from app.agents.graph.agent_v2.validate import error

        if not asks_image(self.state):
            return
        field = field_image(self.state)
        asks: list[Any] = [a for a in self.actions if isinstance(a, ImageAction)]
        for _n, action in creates:
            drawn = bool(action.slides) and action.slide_media == "draw"
            if action.image is None and not drawn:
                action.image = ImageAsk(prompts=[])
            if action.image is not None:
                asks.append(action.image)
                action.image.each_post = action.image.each_post or action.count > 1 and len(action.image.prompts) <= 1
        for ask in asks:
            self.image_settings(ask, field)
        if not asks and not any(a.slides for _n, a in creates):
            if not self.last:
                self.errors.append(error(0, "image", "image_is_asked"))
            else:
                self.warnings.append(("image_not_drawn", "image", None, None))

    def image_settings(self, ask: Any, field: dict) -> None:
        from app.agents.graph.agent_v2.named_settings import image_model, image_models

        if (key := field.get("model")) and ask.model.strip():
            named = image_model(ask.model)
            self.beaten("image.model", image_models()[named].id if named else ask.model, key)
            ask.model = ""
        if (tier := field.get("resolution")) and ask.resolution:
            self.beaten("image.resolution", ask.resolution, tier)
            ask.resolution = ""
        if (shape := field.get("aspect")) and ask.aspect:
            if not ask.aspect_from_skill:
                self.beaten("image.aspect", ask.aspect, shape)
            ask.aspect = None

    def accounts(self, n: int, action: Any) -> None:
        from app.agents.graph.agent_v2.validate import error

        ids = field_of(self.state, "connection_ids")
        if not ids:
            return
        if isinstance(action, CreateAction) and action.networks:
            # A create for some of the given accounts' networks keeps them (posts split by what each network
            # needs): only networks none of the accounts is on are beaten, and the field is cleared
            # when none is left.
            kept = self.given_networks(action.networks, ids)
            if len(kept) != len(action.networks):
                self.beaten_networks(action.networks, ids)
            action.networks = kept
        elif isinstance(action, ScheduleAction) and action.op == "set_accounts":
            self.errors.append(error(n, "accounts", "accounts_are_set"))
        elif isinstance(action, ScheduleAction) and (action.accounts or action.networks):
            if action.accounts and set(map(str, action.accounts)) != set(map(str, ids)):
                self.beaten("connection_ids", list(action.accounts), list(ids))
            elif action.networks:
                self.beaten_networks(action.networks, ids)
            action.accounts, action.networks = [], []

    def given_networks(self, networks: list, ids: list) -> list[str]:
        """``networks`` that one of the given accounts ``ids`` is on, as canonical names, in order."""
        from app.agents.shared.connected_accounts import connected_accounts
        from app.agents.shared.networks import canonical_platform

        mine = {str(i) for i in ids}
        there = {canonical_platform(a.get("platform")) for a in connected_accounts(self.state) if str(a.get("id")) in mine}
        return list(dict.fromkeys(p for p in (canonical_platform(x) for x in networks) if p and p in there))

    def beaten_networks(self, networks: list, ids: list) -> None:
        from app.agents.shared.connected_accounts import connected_accounts
        from app.agents.shared.networks import canonical_platform

        mine = {str(i) for i in ids}
        there = {canonical_platform(a.get("platform")) for a in connected_accounts(self.state) if str(a.get("id")) in mine}
        named = {canonical_platform(x) or str(x) for x in networks}
        if named != there:
            self.beaten("connection_ids", sorted(map(str, named)), list(ids))

    def search(self, action: CreateAction) -> None:
        wanted = field_of(self.state, "web_search")
        if wanted is False and action.web_search.strip():
            action.web_search = ""
            self.warnings.append(("field_over_words", "web_search", False, True))
        elif wanted and action.source in ("topic", "my_text", "link") and not action.web_search.strip() \
                and not self.state.get("_web_search_result"):
            action.web_search = action.brief.strip()[:300]


def bind(state: Any, actions: list, last: bool = False) -> tuple[list[dict], list[Warning]]:
    """Put the caller's fields on ``actions`` (in place): ``(errors, warnings)``, the warnings for
    :func:`commit` once the batch is accepted. ``last``: the batch's last round, nothing more is asked of the agent."""
    if generation_id(state) is None or not fields(state):
        return [], []
    binder = _Binder(state, actions, last)
    creates = [(n, a) for n, a in enumerate(actions, 1) if isinstance(a, CreateAction)]
    for n, action in enumerate(actions, 1):
        if isinstance(action, (CreateAction, EditAction, ThreadAction)):
            binder.model(action)
            binder.length(action)
        if isinstance(action, (CreateAction, EditAction)):
            binder.language(action)
        if isinstance(action, CreateAction):
            binder.post_type(action)
            binder.search(action)
        binder.accounts(n, action)
    binder.count(creates)
    if not no_ai_images(state):
        binder.image(creates)
    return binder.errors, binder.warnings


def commit(state: Any, warnings: list[Warning]) -> None:
    for code, name, used, words in warnings:
        warn(state, code, name, field=used, words=words)


# --------------------------------------------------------------------------- #
# Acts
# --------------------------------------------------------------------------- #
def _scope(generation: str) -> frozenset[str]:
    from uuid import UUID

    from app.database import SessionLocal
    from app.models.post import Post
    from app.services import post_generation_receipts

    db = SessionLocal()
    try:
        ids = post_generation_receipts.chain_posts(db, UUID(generation))
        if not ids:
            return frozenset()
        drafts = db.query(Post.id).filter(Post.id.in_(ids), Post.status == "draft")
        return frozenset(str(i) for (i,) in drafts)
    finally:
        db.close()


async def load_scope(state: Any) -> frozenset[str]:
    """The drafts this run and its ``reply_to`` chain made (their receipts), those still drafts. None on another turn's."""
    generation = generation_id(state)
    return await asyncio.to_thread(_scope, generation) if generation is not None else frozenset()


def _ref_code(state: Any, ref: Any, scope: frozenset[str], own_only: bool = False) -> Optional[str]:
    from app.agents.graph.agent_v2.validate import ref_kind, resolve_board_ref

    kind = ref_kind(ref)
    if kind == "made":
        return None
    if kind == "cal":
        return "not_allowed_here"
    board_id, code = resolve_board_ref(state, ref)
    if code:
        return None  # ``check_ref``'s own refusal
    post = next((p for p in state.get("posts") or [] if str(p.get("id")) == board_id), {})
    return "own_posts_only" if own_only or str(post.get("saved_draft_id") or "") not in scope else None


def _refs(action: Any) -> list[str]:
    target = str(getattr(action, "target", "") or "").strip()
    return [*([target] if target else []), *(getattr(action, "targets", None) or [])]


def act_code(state: Any, action: Any, scope: frozenset[str]) -> Optional[str]:
    """Why this action is not one of a generation's, else None."""
    own_only = False
    if isinstance(action, CreateAction):
        return "not_allowed_here" if action.replaces or action.combine or action.replace_all else (
            "no_ai_images" if no_ai_images(state) and (action.image is not None or _draws_slides(action)) else None)
    if isinstance(action, ImageAction):
        if no_ai_images(state):
            return "no_ai_images"
        if not action.targets:
            return "image_needs_post"
    elif isinstance(action, MediaAction):
        if action.op == "save_to_library" or not _refs(action):
            return "not_allowed_here"
    elif isinstance(action, ManageAction):
        if action.op != "save_draft":
            return "not_allowed_here"
        own_only = True
    elif isinstance(action, ScheduleAction):
        if action.op not in SETUP_OPS and action.op not in SCHEDULING_OPS:
            return "not_allowed_here"
        own_only = action.op in SCHEDULING_OPS
    elif not isinstance(action, (EditAction, ThreadAction)):
        return "not_allowed_here"
    return next((code for ref in _refs(action) if (code := _ref_code(state, ref, scope, own_only))), None)


def _draws_slides(action: CreateAction) -> bool:
    return bool(action.slides) and action.slide_media == "draw"


def refusals(state: Any, actions: list, scope: Optional[frozenset[str]] = None) -> list[dict]:
    """The batch's acts a generation's turn may not make (module docstring); [] on every other turn. No ``scope``:
    no draft is in it. A change of a post its own place already schedules would meet a queued post: it goes first."""
    from app.agents.graph.agent_v2.validate import error

    if generation_id(state) is None:
        return []
    out = []
    for n, action in enumerate(actions, 1):
        if code := act_code(state, action, scope or frozenset()):
            out.append(error(n, "kind", code))
        if isinstance(action, CreateAction) or isinstance(action, ScheduleAction) and action.op in SCHEDULING_OPS:
            continue
        refs = {str(r).strip() for r in _refs(action)}
        for k, earlier in enumerate(actions[:n - 1], 1):
            placed = isinstance(earlier, CreateAction) and earlier.place is not None and earlier.place.publish
            queued = isinstance(earlier, ScheduleAction) and earlier.op in SCHEDULING_OPS
            if placed and f"${k}" in refs or queued and refs & {str(r).strip() for r in earlier.targets}:
                out.append(error(n, "kind", "schedule_last"))
                break
    return out


async def run_refusal(state: Any, action: Any) -> Optional[str]:
    """The same check as the action runs, the drafts' state read now: its code, else None."""
    if generation_id(state) is None:
        return None
    code = act_code(state, action, await load_scope(state))
    if code:
        logger.info("[GRAPH:v2] generation: %s refused as it ran (%s)", getattr(action, "kind", "?"), code)
    return code


async def guard_tool(tool: Any, args: dict, tool_context: Any) -> Optional[dict]:
    """``before_tool_callback`` of ``chat_agent``: on a generation's turn only :data:`TOOLS` run."""
    state = tool_context.state
    if generation_id(state) is None:
        return None
    if tool.name not in TOOLS:
        logger.info("[GRAPH:v2] generation: tool %s refused", tool.name)
        return {"status": "error", "error": "not_allowed_here", "message": REFUSED_LINE}
    if tool.name == "web_search" and field_of(state, "web_search") is False:
        return {"status": "error", "error": "web_search_off",
                "message": "The caller turned web search off for this request: write from what it gives."}
    return None


# --------------------------------------------------------------------------- #
# What the agent is told
# --------------------------------------------------------------------------- #
def generation_block(state: Any) -> str:
    """The per-turn rules of a generation's turn, or ''."""
    if generation_id(state) is None:
        return ""
    queue = ("Their words may schedule this request's own new posts ($N or a create's place), as the last action on "
             "them." if may_schedule(state) else
             "It can't schedule: their words asking to still go in place or a schedule action; code dates the draft.")
    lines = [
        "## A request by an app (generate_post)",
        "The newest message is the user's, sent by an app: nobody is there to answer. Do it rather than ask; ask only "
        "what it can't be done without. One new post, from a raw thought too, unless the message or the app's count "
        "says more. New posts are saved as drafts by code. Possible here: create (replacing "
        "nothing), edit, thread, image or media on this request's drafts and those it replies to, their set-up, saving "
        f"and scheduling its own new posts. {queue} Anything else (publishing now, other posts, settings, library, "
        "feeds): don't; say it isn't done here.",
    ]
    if no_ai_images(state):
        lines.append("No AI image can be made here: none, nor drawn slides (slide_media text); say so if they ask.")
    if set_fields := _fields_line(state):
        lines.append(f"The app set, and code applies over the words: {set_fields}. These are what is used: your message "
                     "and reply never name another choice the words make for them. Put in an action's fields only what "
                     "the message itself says.")
    if any(n.get("cannot") for n in named_skills(state)):
        lines.append("A saved skill not applied (above) that the message asks for: call `use_skill` with it all the same, "
                     "before anything else; the app is told why.")
    return "\n".join(lines) + "\n\n"


def _fields_line(state: Any) -> str:
    from app.agents.graph.agent_v2.named_settings import image_models, text_models

    own = fields(state)
    parts = [f"{name} {own[name]}" for name in ("post_type", "max_chars") if own.get(name) is not None]
    if slug := own.get("model"):
        parts.insert(0, f"model {text_models().get(slug, slug)} ({slug})")
    if own.get("language"):
        parts.append(f"language {own['language'].get('name')}")
    if own.get("count") is not None:
        parts.append(f"count {own['count']} posts in all (with one angle each)")
    if own.get("image") is not None and not no_ai_images(state):
        chosen = field_image(state)
        if (key := chosen.get("model")) in image_models():
            chosen["model"] = image_models()[key].label
        chosen_words = "".join(f", {name} {value}" for name, value in chosen.items())
        parts.append("an image for each post (a create's image with prompts, one sentence each)"
                     f"{chosen_words}")
    if own.get("connection_ids"):
        parts.append("the accounts")
    if own.get("web_search") is not None:
        parts.append("a web search first" if own["web_search"] else "no web search")
    return "; ".join(parts)


__all__ = ["REFUSED_LINE", "TOOLS", "act_code", "bind", "commit", "generation_block", "guard_tool", "load_scope",
           "refusals", "run_refusal"]

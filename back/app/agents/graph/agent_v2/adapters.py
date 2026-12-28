"""The create action through today's apply nodes; the shared pieces of every adapter.

An adapter (``executor.ADAPTERS``; edit and thread in ``edit_adapters``, the calendar's, manage and image in
``calendar_adapters``) is an async generator over the executor's ``ctx``, the action and the posts each
earlier action made (``{n: board ids}``, for ``$N``): it yields the nodes' progress chips
as they come and, last, one :class:`ActionResult`. Today's nodes run as they are, each to its own
finalizer (AV2-002), under the executor's switches (no hidden re-plan, scoped run ids).

Create: the action becomes the ``PostPlan`` the planner wrote (:func:`post_plan`), its brief the
hand-off brief (``dispatch``), its replaced posts the router's regenerate ids; then
``create_dispatch`` -> ``create_place`` -> ``draw`` -> ``create_finalize``. A link source is read
first as ``link_context`` reads it; a failed read goes straight to the finalizer with its error.
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.named_zone import zoned
from app.agents.graph.agent_v2.validate import resolve_board_ref
from app.agents.shared.turn_quotes import AGENT_READ

logger = logging.getLogger(__name__)


@dataclass
class ActionResult:
    """What one action did: its reply text, whether it did nothing billable, the board posts it
    made, the code of a failure, and the posts (``"id:<board id>"`` / ``"cal:<post id>"``) a schedule op of
    it was refused on: a later send of those waits, the action's other posts go on."""

    ok: bool
    noop: bool
    text: str = ""
    post_ids: list[str] = field(default_factory=list)
    code: str = ""
    refused: list[str] = field(default_factory=list)
    #: Part of what was asked was done although ``ok`` is false (one of two posts saved): the turn's reads
    #: are paid for as a done action's are (``executor``).
    some_done: bool = False
    #: The chat photos (their numbers) it drew or took from a video (``frame_at``): a later video of the batch starts
    #: on one or shows it (``start_image``, ``reference_images``).
    photos: list[int] = field(default_factory=list)
    #: A video's card offered to check, nothing started: the agent's message (its plan, what all the parts cost
    #: together) is true beside it, so the reply says it (``executor``).
    offered: bool = False


@dataclass
class _Step:
    output: Any = None
    message: str = ""


def error_code(summary: Any) -> str:
    """The structured code of a step refused before it ran (``credit_limit``); '' for any other outcome."""
    return str(summary.get("error_code") or "") if isinstance(summary, dict) else ""


def _text_of(event: Event) -> str:
    from app.agents.graph.progress import parse_progress_marker

    parts = event.content.parts if event.content is not None else None
    texts = [p.text for p in parts or [] if p.text and not getattr(p, "thought", False)]
    return "" if any(parse_progress_marker(t) for t in texts) else "".join(texts).strip()


async def run_step(func: Any, ctx: Any, node_input: Any, step: _Step) -> AsyncIterator[Event]:
    """Run one of today's node functions (an async generator, a coroutine or a plain function)
    as its FunctionNode would: its chips yielded on, its output and message kept in ``step``."""
    result = func(ctx, node_input)
    if inspect.isasyncgen(result):
        async for event in result:
            if isinstance(event, Event) and event.output is not None:
                step.output = event.output
            elif isinstance(event, Event) and _text_of(event):
                step.message = _text_of(event)
            elif isinstance(event, Event):
                yield event
        return
    if inspect.isawaitable(result):
        result = await result
    if isinstance(result, Event):
        if result.output is not None:
            step.output = result.output
        elif _text_of(result):
            step.message = _text_of(result)
    elif result is not None:
        step.output = result


# --- create ---------------------------------------------------------------------------------- #
_SUB_MODES = {"topic": "CREATE", "my_text": "FROM_TEXT", "link": "FROM_LINK", "format": "FORMAT"}


def agent_read(is_set: Any) -> str:
    """A plan's quote field for what the agent read in the chat and set; "" for what it left out."""
    return AGENT_READ if is_set else ""


def post_plan(state: Any, action: CreateAction, from_set: Optional[dict] = None) -> dict:
    """The ``PostPlan`` (with its ``PlanActionFields``) the planner would have written for
    ``action``: the agent's fields put where today's create path reads them, each set one's quote
    field saying it is the agent's read of the chat (:func:`agent_read`). A Set (``from_set``,
    ``set_adapters.resolve_set``) names the accounts: its networks in its order, its accounts by id, as an account the user
    named (``destination_account.requested_accounts``)."""
    from app.agents.graph.pipeline.schemas import PostPlan
    from app.agents.shared.networks import canonical_platform

    lengths = action.char_limit is not None or action.char_target is not None
    image, place = action.image, action.place
    prompts = [p for p in (image.prompts if image else []) if p.strip()]
    thread = action.thread_parts is not None
    named = [str(cid) for cid in (from_set or {}).get("connection_ids") or []]
    wanted = (from_set or {}).get("platforms") if named else action.networks
    networks = list(dict.fromkeys(n for n in (canonical_platform(x) for x in wanted or []) if n))
    plan = {
        "sub_mode": _SUB_MODES[action.source],
        "brief": action.brief,
        "count": action.count,
        "count_quote": agent_read(action.count > 1),
        "count_explicit": True,
        "is_thread": thread,
        "thread_parts": action.thread_parts or None,
        "single_post": action.single_post,
        "single_post_quote": agent_read(action.single_post),
        "per_network": action.per_network,
        "slides": action.slides,
        "slides_quote": agent_read(action.slides),
        "slide_media": action.slide_media,
        "web_search_query": action.web_search.strip() or None,
        "user_char_limit": action.char_limit,
        "char_limit_quote": agent_read(action.char_limit is not None),
        "user_char_target": action.char_target,
        "char_target_quote": agent_read(action.char_target is not None),
        "length_counts": "post_characters" if lengths else "",
        "source_text": action.my_text if action.source in ("my_text", "format") else "",
        "source_start": action.my_text_start if action.source in ("my_text", "format") else "",
        "source_end": action.my_text_end if action.source in ("my_text", "format") else "",
        "keep_wording": action.keep_wording,
        "keep_wording_quote": agent_read(action.keep_wording),
        "exact_text": action.source == "my_text" and action.keep_wording and not action.layout,
        "angles": action.angles,
        "post_topics": action.post_topics,
        "output_language": action.language.strip() or None,
        "output_language_quote": agent_read(action.language.strip()),
        "closed_facts": action.closed_facts,
        "from_source": action.from_source,
        "link_request": "include" if action.link == "in_post" else action.link,
        "link_request_quote": agent_read(action.link != "auto"),
        "link_in_post": action.link == "in_post",
        "link_in_post_quote": agent_read(action.link == "in_post"),
        "first_comment": action.first_comment,
        "first_comment_quote": agent_read(action.first_comment),
        "photos": action.photos,
        "photos_one_each": bool(action.photos_each and len(action.photos) > 1),
        # The networks the post goes to: the first is written for (its main text, content_platform),
        # the others ride as its versions (``destination_account.several_networks``).
        "destination_platform": networks[0] if networks else None,
        "also_destinations": networks[1:],
        "destination_quote": agent_read(networks),
    }
    if named:
        plan.update({"destination_accounts": named, "destination_accounts_quote": AGENT_READ})
    if image is not None:
        plan.update({
            "media_request": "generate",
            "image_quote": AGENT_READ,
            "image_prompt": prompts[0] if prompts else "",
            "image_prompts": prompts if len(prompts) > 1 else [],
            "image_each_post": image.each_post,
            "image_aspect": image.aspect,
            "image_photos": image.from_photos,
        })
    if place is not None:
        times = [zoned(at, place.at_zone) for at in place.at] if place.where == "at" else []
        plan.update({
            "placement_where": place.where,
            "placement_schedule": place.publish,
            "placement_quote": AGENT_READ,
            "placement_at": times[0] if times else "",
            "placement_times": times if len(times) > 1 else [],
            "placement_at_quote": agent_read(times),
            "placement_hour_quote": agent_read(times and not place.day_only),
            "placement_from": place.from_day if place.where != "at" else "",
            "placement_until": place.until_day if place.where != "at" else "",
            "placement_from_quote": agent_read(place.where != "at" and place.from_day),
        })
    return PostPlan.model_validate(plan).model_dump()


def prepare_create(state: Any, action: CreateAction) -> None:
    """The state today's router and hand-off leave for a create (``routing.route_mapper``)."""
    from app.agents.graph.agent_v2.named_settings import set_for_create
    from app.agents.graph.pipeline.authorization import ASKS_TO_REPLACE_ALL_KEY
    from app.agents.graph.pipeline.kept_words import THEIR_SPAN_KEY
    from app.agents.graph.pipeline.regeneration import COMBINE_KEY, REGENERATE_IDS_KEY, drop_selection
    from app.agents.tools.handoff import HANDOFF_BRIEF_KEY, HANDOFF_POST_COUNT_KEY

    state["_turn_intent"] = "CREATE"
    set_for_create(state, action)
    if action.place is not None and action.place.where == "at" and action.place.at_zone.strip():
        from app.agents.action_settings import set_named_zone

        set_named_zone(state, action.place.at_zone)  # the reply tells its time there too
    state[THEIR_SPAN_KEY] = action.source in ("my_text", "format")
    state[HANDOFF_BRIEF_KEY] = action.brief.strip()
    state[HANDOFF_POST_COUNT_KEY] = action.count
    ids = list(dict.fromkeys(pid for pid, _code in (resolve_board_ref(state, r) for r in action.replaces) if pid))
    if ids:
        if drop_selection(state, ids):
            logger.info("[GRAPH:v2] create: selection dropped, the action replaces posts %s", ids)
        state[REGENERATE_IDS_KEY] = ids
        state[COMBINE_KEY] = bool(action.combine and len(ids) >= 2)
    # "Replace all my posts": the earlier posts are offered for the archive (its button does it).
    state[ASKS_TO_REPLACE_ALL_KEY] = bool(action.replace_all)


def _staged_posts(state: Any) -> list[str]:
    """The new posts staged this turn (``_pending_post:<id>``), in the order their writers were given them."""
    plain = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    staged = [v for k, v in plain.items() if k.startswith("_pending_post:") and isinstance(v, dict) and v.get("id")]
    return [str(p["id"]) for p in sorted(staged, key=lambda p: p.get("planned_ordinal") or 0)]


def batch_covers(state: Any) -> set[int]:
    """The chat photo numbers this turn's batch makes a video's cover (``Setting.photo``): a cover is never also
    a post's media (``settings_cover``), so no create or edit of the batch puts one on a post."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY

    kept = state.get(BATCH_KEY)
    raw = kept.get("actions") if isinstance(kept, dict) else None
    return {s["photo"] for a in raw or [] if isinstance(a, dict) and a.get("kind") == "schedule"
            for s in a.get("settings") or []
            if isinstance(s, dict) and isinstance(s.get("photo"), int) and not isinstance(s["photo"], bool)
            and s["photo"] > 0}


def batch_inputs(state: Any, sent: list[int]) -> set[int]:
    """The chat photo numbers this turn's batch makes an AI video or picture from: a video's frames and
    reference photos — none named on a new clip: this message's photos (``sent``), its first the start and the rest
    the scene (``video_adapters``) — and a picture's ``from_photos``, ``example_photos`` and ``redo_of``. A create
    beside them that names no photo never takes one onto its post: "a video from photo 1 and a Shorts post with it"
    put photo 1 on the post, and the post's media rules (no photo beside a video) refused the clip."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY

    kept = state.get(BATCH_KEY)
    raw = kept.get("actions") if isinstance(kept, dict) else None

    def numbers(*values: Any) -> set[int]:
        out: set[int] = set()
        for v in values:
            for n in v if isinstance(v, list) else [v]:
                if isinstance(n, int) and not isinstance(n, bool) and n > 0:
                    out.add(n)
        return out

    used: set[int] = set()
    for a in raw or []:
        if not isinstance(a, dict):
            continue
        if a.get("kind") == "image":
            used |= numbers(a.get("from_photos") or [], a.get("example_photos") or [], a.get("redo_of"))
        elif a.get("kind") == "backdrop":  # put on the post by the action itself, on its background
            used |= numbers(a.get("photos") or [], a.get("background_photo"))
        elif a.get("kind") == "video":
            used |= numbers(a.get("start_photo"), a.get("end_photo"), a.get("reference_photos") or [])
            from_chat = not (a.get("from_video") or a.get("edit_parts") or a.get("frame_at") is not None)
            if from_chat and not a.get("start_photo") and not a.get("start_image"):
                used |= set(sent)
    return used


def turn_photos_for(state: Any, action: CreateAction) -> tuple[list[int], list[int]]:
    """``(the photos this create names, the photos this message sent it may take when it names none)``, read
    from the batch's fields. Only the batch's one create, naming no photo, takes the message's
    attachments, as today's create turn does; a create beside another one takes only what it names (
    a YouTube create named the video, the Bluesky and Threads creates beside it got the video and the cover).
    A cover is in neither list (:func:`batch_covers`), nor a photo sent only to be read (``material_photos``: a
    screenshot of facts made a post and went on it), nor one the batch's video or picture
    is made from (:func:`batch_inputs`)."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
    from app.services.chat_attachments import registry

    kept = state.get(BATCH_KEY)
    raw = kept.get("actions") if isinstance(kept, dict) else None
    creates = [a for a in raw or [] if isinstance(a, dict) and a.get("kind") == "create"]
    covers = batch_covers(state)
    named = [n for n in action.photos if n not in covers and n not in action.material_photos]
    if action.photos or len(creates) > 1:
        return named, []
    from app.agents.graph.pipeline.post_photos import sent_visual_ids

    sent = registry.photo_numbers(state, sent_visual_ids(state))  # never an audio sent
    inputs = batch_inputs(state, sent)
    return named, [n for n in sent if n not in covers and n not in action.material_photos and n not in inputs]


async def run_create(ctx: Any, action: CreateAction, made: Optional[dict] = None,
                     ) -> AsyncIterator[Union[Event, ActionResult]]:
    """One create of the batch with only its own photos (:func:`turn_photos_for`), then today's create nodes."""
    from app.agents.graph.pipeline.post_photos import TURN_PHOTOS_KEY

    from app.agents.graph.pipeline.chat_documents import CREATE_DOCUMENTS_KEY
    from app.agents.graph.pipeline.chat_videos import CREATE_VIDEOS_KEY

    named, turn = turn_photos_for(ctx.state, action)
    ctx.state[TURN_PHOTOS_KEY] = turn
    # The documents this create writes from (``chat_documents.create_numbers``); none named: this
    # message's own when it is the batch's only create, as its photos are.
    ctx.state[CREATE_DOCUMENTS_KEY] = list(action.documents) or None
    ctx.state[CREATE_VIDEOS_KEY] = [*action.photos, *action.material_photos] or None
    try:
        async for item in _run_create(ctx, action.model_copy(update={"photos": named}), made):
            yield item
    finally:
        ctx.state[TURN_PHOTOS_KEY] = None
        ctx.state[CREATE_DOCUMENTS_KEY] = None
        ctx.state[CREATE_VIDEOS_KEY] = None


async def _run_create(ctx: Any, action: CreateAction, made: Optional[dict] = None,
                      ) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.generation_facts import note_post_type
    from app.agents.graph.agent_v2.generation_placing import schedule_placed
    from app.agents.graph.agent_v2.named_settings import model_gone_line, writer_gone
    from app.agents.graph.finalize import create_finalize_node
    from app.agents.graph.pipeline.context import link_read_pending, read_turn_link
    from app.agents.graph.pipeline.create_place import create_place_node
    from app.agents.graph.pipeline.destination_account import IN_ORDER_KEY
    from app.agents.graph.pipeline.dispatch import create_dispatch_node
    from app.agents.graph.pipeline.kept_words import THEIR_SPAN_KEY
    from app.agents.graph.pipeline.image_draw import draw_node
    from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
    from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY
    from app.agents.graph.pipeline.source_request import find_url, turn_url
    from app.agents.graph.progress import progress_event
    from app.agents.graph.reply_language import localize_reply
    from app.services.turn_credits import CREDIT_LIMIT

    state = ctx.state
    if writer_gone(state, action):
        yield ActionResult(ok=False, noop=True, text=await localize_reply(state, model_gone_line()), code="unknown_model")
        return
    from_set: Optional[dict] = None
    if action.set.strip():
        from app.agents.graph.agent_v2.set_adapters import resolve_set

        from_set = await resolve_set(state, action.set.strip())
        if "error" in from_set:
            yield ActionResult(ok=False, noop=True, text=await localize_reply(state, from_set["error"]),
                               code=from_set["code"])
            return
    prepare_create(state, action)
    state[IN_ORDER_KEY] = bool(from_set)  # a Set's first account is its primary, whatever the chat's main one is
    set_refused: list[str] = []
    staged_before = set(_staged_posts(state))
    summary: Optional[dict] = None
    if action.source == "link":
        # Normalised as ``read_link`` normalises it: a page it read this turn is this create's source, one fetch.
        raw = action.url.strip()
        url = (find_url(raw) or raw) if raw else turn_url(state, state.get("_turn_message") or "") or ""
        if link_read_pending(state, url):
            yield progress_event("extract_link_content")
        error = await read_turn_link(ctx, url)
        if error:
            failed = state.get(LINK_READ_FAILED_KEY) or {}
            summary = {"link_error": error, "error_code": failed.get("reason") if failed.get("reason") == CREDIT_LIMIT else ""}
    if summary is None:
        step = _Step()
        async for event in run_step(create_dispatch_node, ctx, post_plan(state, action, from_set), step):
            yield event
        if from_set:  # before the placing: a post scheduled now is saved with them
            from app.agents.graph.agent_v2.set_adapters import apply_setup

            set_refused = await apply_setup(state, from_set, [p for p in _staged_posts(state) if p not in staged_before])
        for func in (create_place_node, draw_node):
            step = _Step(output=step.output)
            async for event in run_step(func, ctx, step.output, step):
                yield event
        summary = await schedule_placed(state, step.output)
    final = _Step()
    async for event in run_step(create_finalize_node, ctx, summary, final):
        yield event
    state[THEIR_SPAN_KEY] = False  # this create's alone (prepare_create)
    made = (state.get(PENDING_CREATED_KEY) or {}).get("post_ids") or []
    if not made:
        # The Recreate button's board keeps no batch (dispatch): its new posts are this action's all the same,
        # so "$1" after it names them.
        made = [pid for pid in _staged_posts(state) if pid not in staged_before]
    note_post_type(state, made)
    text = final.message
    if from_set and made:
        from app.agents.graph.agent_v2.set_adapters import setup_lines

        text = "\n".join(x for x in (text, await localize_reply(state, setup_lines(from_set, set_refused))) if x)
    noop = bool(state.get("_noop"))
    yield ActionResult(ok=bool(made) or not noop, noop=noop, text=text, post_ids=[str(p) for p in made],
                       code=error_code(summary))


__all__ = ["ActionResult", "batch_covers", "post_plan", "prepare_create", "run_create", "run_step", "turn_photos_for"]

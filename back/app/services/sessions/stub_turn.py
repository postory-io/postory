"""The local-stack stand-in for a Studio turn (``settings.studio_stub_turn``).

The project runs no model in a session, yet a Studio chat has to be walked end to
end on a local stack. With the flag on, ``chat.dispatch_turn`` sends each message
one of two ways:

* **a structured stub message** runs the real graph (the Celery turn) with no model
  in it: the message is exactly ``stub:`` followed by a JSON object naming a router
  intent and the plan that intent's planner would have returned::

      stub:{"intent": "SCHEDULE", "plan": {"operations": [{"action": "show_slots"}]}}
      stub:{"intent": "SCHEDULE", "plan": {"operations": [{"action": "schedule_next_slot", "list": "board", "position": 1}]}}
      stub:{"intent": "SCHEDULE", "plan": {"operations": [{"action": "publish_now", "list": "board", "position": -1}]}}

  ``plan`` is a ``SchedulePlan`` (``agents/graph/pipeline/schedule_schemas.py``);
  ``posts_entry`` routes the turn to that intent's branch without the router and
  the branch uses the plan without its planner (``schedule.stub_plan``). Everything
  after the plan is real: the ops, their checks (a time is used only when its
  ``at_quote`` is in the message, so a stub that schedules at a time carries the
  quote in the JSON too), refusals, receipts, offers and the Plan tab.

  ``CREATE`` and ``EDIT`` stubs also carry ``writer``, the ``WriterOutput`` the
  writer model would have returned (``{"text": …, "parts": null}``); every writer
  attempt of the turn gets it (``writers.run_writer_attempt``), and the other
  networks' versions get the canned writer below (``versions._model_writer``)::

      stub:{"intent": "EDIT", "plan": {"operations": [{"post_id": 1, "op": "polish", "instruction": "Shorter"}]}, "writer": {"text": "Edited text"}}
      stub:{"intent": "CREATE", "plan": {"sub_mode": "FROM_TEXT", "brief": "A post", "count": 1, "count_explicit": true, "count_quote": "one post", "media_request": "generate", "image_prompt": "a red bike"}, "writer": {"text": "A new post"}}
      stub:{"intent": "CREATE", "plan": {"sub_mode": "FROM_TEXT", "brief": "From my numbers", "count": 1, "count_explicit": true, "count_quote": "one post", "history_request": {"mode": "top"}}, "writer": {"text": "What worked"}}

  An EDIT ``plan`` is an ``EditPlan`` — an op's ``post_id`` may be the board
  position (1-based, -1 the last) instead of the id — and runs the real edit
  dispatch and D7's per-network re-adapt (``edit_versions``); a CREATE ``plan`` is
  a ``PostPlan`` and runs the real dispatch and ``create_place``: its
  ``media_request: "generate"`` draws its image in the turn (``create_draw``; the
  local stack's ``images_stub_provider``), its
  ``history_request`` reads the account's saved data (D8, ``refresh=False``) so the
  reply carries the "Your numbers" chip. ``FROM_TEXT`` skips the batch's semantic
  duplicate guard (an embedding call); a ``count`` holds only with ``count_explicit``
  and its ``count_quote`` (in the JSON, so in the message), else the default batch
  gets the same text in each post.
  Only intents in :data:`STUB_INTENTS` are read; anything else is not a stub;
* **a button turn no model reads** (:data:`GRAPH_BUTTON_INTENTS`: the archive and
  delete offers, Delete forever, Publish now, the post card's Queue / Publish now… /
  Save as draft, the composer's Generate image) runs the real graph too;
* **any other message** — D5's canned writer, inline after both gates instead of
  the graph: the message becomes one post for the main account (cut by words to
  its limit), and ``versions.build_versions`` writes the other networks' versions
  through a canned writer — the real profile dedupe, length check, retry, split,
  mapping and counter. The request row bills them as a real turn would.
  A ``generate_post`` turn gets its ``count`` posts; an AI app's chat
  (``placement_default``) has them placed by the real ``studio_placement`` a create turn runs —
  saved, dated at spread free slots, receipts and reply lines included.

Structured JSON only: no word of a message decides anything. The flag
defaults off and production never sets it
(``tests/unit/agents/test_network_versions.py`` asserts both).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import uuid4

from app.models.user import User
from app.services.post_length import post_length


#: What a structured stub message starts with (module docstring).
STUB_PREFIX = "stub:"
#: Router intents a structured stub may name.
STUB_INTENTS = ("SCHEDULE", "CREATE", "EDIT")
#: The intents whose stub carries the writer's output (``writer``).
WRITER_INTENTS = ("CREATE", "EDIT")
#: Button intents whose turn no model reads: with the stub on they still run the graph.
GRAPH_BUTTON_INTENTS = (
    "archive_posts", "queue_post", "offer_publish", "save_post",
    "generate_image", "format_post",
)


def structured_stub(message: Any) -> Optional[dict]:
    """``{"intent", "plan", "writer"}`` of a structured stub message, else None —
    always None with the flag off (module docstring). A CREATE or EDIT stub with no
    ``writer`` object is no stub."""
    from app.config import settings

    if not settings.studio_stub_turn or not isinstance(message, str):
        return None
    text = message.strip()
    if not text.startswith(STUB_PREFIX):
        return None
    try:
        payload = json.loads(text[len(STUB_PREFIX):])
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("intent") not in STUB_INTENTS:
        return None
    plan, writer = payload.get("plan"), payload.get("writer")
    if not isinstance(plan, dict):
        return None
    if payload["intent"] in WRITER_INTENTS and not isinstance(writer, dict):
        return None
    return {"intent": payload["intent"], "plan": plan, "writer": writer}


def stub_of(state: Any, intent: str) -> Optional[dict]:
    """This turn's structured stub when it names ``intent``, else None."""
    stub = structured_stub(state.get("_turn_message")) if state is not None else None
    return stub if stub and stub["intent"] == intent else None


def stub_writer_output(state: Any):
    """The ``WriterOutput`` this turn's CREATE / EDIT stub carries, else None."""
    from app.agents.graph.pipeline.schemas import WriterOutput

    stub = structured_stub(state.get("_turn_message")) if state is not None else None
    if not stub or stub["intent"] not in WRITER_INTENTS:
        return None
    try:
        return WriterOutput(**stub["writer"])
    except Exception:  # a malformed stub writes nothing; the branch reports it
        return None


def stub_edit_plan(state: Any) -> Optional[dict]:
    """An EDIT stub's plan with each op's board position turned into that post's id."""
    stub = stub_of(state, "EDIT")
    if stub is None:
        return None
    board = [p.get("id") for p in state.get("posts") or [] if isinstance(p, dict)]
    ops = []
    for op in stub["plan"].get("operations") or []:
        if isinstance(op, dict) and isinstance(op.get("post_id"), int) and board:
            n = op["post_id"]
            index = n - 1 if n > 0 else len(board) + n
            op = {**op, "post_id": board[index] if 0 <= index < len(board) else str(n)}
        ops.append(op)
    return {**stub["plan"], "operations": ops}


def runs_graph(message: Any, intent: Optional[str]) -> bool:
    """With the flag on: does this turn run the real graph (a structured stub or a
    button no model reads) rather than the canned writer?"""
    return intent in GRAPH_BUTTON_INTENTS or structured_stub(message) is not None


def _cut(text: str, platform: str, limit: int) -> str:
    """``text`` cut at a word to fit ``limit`` as ``platform`` counts it."""
    words, out = text.split(), ""
    for word in words:
        candidate = f"{out} {word}".strip()
        if post_length(platform, candidate) > limit:
            break
        out = candidate
    return out or text[:limit]


async def _canned_writer(brief: str, run_id: str, target) -> Optional[object]:
    """First try runs long (so the retry path runs), the retry fits."""
    from app.agents.graph.pipeline.schemas import WriterOutput
    from app.agents.graph.pipeline.versions import _label

    profile = target.profile
    base = " ".join(target.base_parts)
    text = f"{base}\n\n— written for {_label(profile.platform)}"
    if run_id.endswith("try1"):
        text = f"{text} {'more ' * (profile.limit // 5 + 1)}"
    elif post_length(profile.platform, text) > profile.limit:
        text = _cut(text, profile.platform, profile.limit)
    return WriterOutput(text=text)


async def run_stub_turn(db, user: User, session_id: str, message: str, *, generation: Optional[tuple] = None) -> None:
    """``generation``: the post generation this turn is, ``(its id, its task id)`` — its saves are
    receipted, its row keyed and its end written as the worker's are (``turn_finish.bill_turn``)."""
    from app.services import generation_scope

    with generation_scope.bound(generation[0] if generation else None):
        await _run_stub_turn(db, user, session_id, message, generation[1] if generation else None)


async def _run_stub_turn(db, user: User, session_id: str, message: str, task_id: Optional[str]) -> None:
    from app.agents.graph.pipeline.versions import account_profile, build_versions, chat_accounts
    from app.services import plan_limits
    from app.services.adk_session import append_assistant_message, append_user_message, get_session
    from app.services.agent_requests import record_agent_request
    from app.agents.generation_turn import field_of
    from app.agents.slug_compat import base_model_slug
    from app.services.sessions.accounts import NETWORK_VERSIONS_KEY

    session = await get_session(user.id, session_id, with_events=False)
    state = dict(session.state or {}) if session else {}
    accounts = chat_accounts(state)
    profile = account_profile(*accounts[0][1:]) if accounts else None
    # A generation's own count: that many posts, each its own text, so its placement can be walked.
    count = max(1, min(int(field_of(state, "count") or 1), 10))
    posts: list[dict] = []
    charged = 0
    for n in range(1, count + 1):
        text = message.strip() or "Stub post"
        text = f"{text} ({n}/{count})" if count > 1 else text
        if profile is not None:
            text = _cut(text, profile.platform, profile.limit)
        now = datetime.now(timezone.utc).isoformat()
        post = {
            "id": str(uuid4()), "post": text, "parts": None, "is_thread": False,
            "created_at": now, "updated_at": now, "archived_at": None, "model": None,
            "content_platform": profile.platform if profile else None,
        }
        if len(accounts) > 1:
            outcome = await build_versions(post, accounts, write=_canned_writer)
            post["per_connection_settings"] = outcome.settings
            charged += outcome.charged
        posts.append(post)
    reply = f"Stub turn: {count} post(s) for {len(accounts) or 1} account(s), {charged} network version(s)."
    delta: dict = {}
    placement = _place_stub_posts(db, user, {**state, "_turn_message": message}, posts)
    if placement:
        lines, log = placement
        reply = "\n\n".join([reply, *lines])
        delta["_action_cards_log"] = log
    # The transcript a real turn leaves: the user's message, then a reply carrying
    # the post (a session with no user event reads as "first message wasn't sent").
    from app.services.sessions.messages import user_event_delta

    await append_user_message(user.id, session_id, message, state_delta=user_event_delta(state))
    await append_assistant_message(
        user.id, session_id, reply,
        state_delta={"posts": [*(state.get("posts") or []), *posts], "selected_post_id": posts[-1]["id"],
                     NETWORK_VERSIONS_KEY: charged, **delta},
    )
    model = base_model_slug(state)  # its price, as a real turn's
    parts = {"posts": len(posts), **({"model": model} if model else {})}
    if task_id is not None:
        from app.services.turn_finish import bill_turn

        bill_turn(task_id, str(user.id), session_id, status="success", network_versions=charged,
                  parts=parts, merged=True)
        return
    record_agent_request(
        db, user.id, session_id, status="success", model=None, network_versions=charged,
        parts=parts,
    )
    plan_limits.settle_extra_credits(db, user)


def _place_stub_posts(db, user: User, state: dict, posts: list[dict]) -> Optional[tuple[list[str], list]]:
    """The real placement a create turn runs (``create_place``), for the stub's posts:
    ``(reply lines, action-card log)``, or None when the chat places nothing. Marks the
    saved drafts on ``posts`` in place."""
    from app.agents.graph.pipeline.create_place import placement_lines
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
    from app.agents.graph.schedule_finalize import build_cards, log_cards
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services.studio_placement import place, resolve, saved_marks
    from app.services.studio_plan import chat_connections, in_account_order, state_connection_ids

    placement = resolve(state, None)
    if placement is None:
        return None
    results, saved = place(db, user, state, posts, placement)
    marks = saved_marks(results, saved)
    for post in posts:
        if marks.get(post["id"]):
            post.update(**marks[post["id"]], saved_revision=post["updated_at"])
    state[SCHEDULE_ACCOUNTS_KEY] = {
        str(c.id): c.platform
        for c in in_account_order(db, user, chat_connections(db, user, state_connection_ids(state)))
    }
    log_cards(state, build_cards(state, results))
    return placement_lines(state, results), state.get(ACTION_CARDS_LOG_KEY) or []

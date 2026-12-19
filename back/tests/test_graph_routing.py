"""Graph engine: entry routing, route-decision parsing, URL detection."""

import pytest
from google.genai import types

from app.agents.graph.pipeline.context import find_url
from app.agents.graph.posts_workflow import posts_entry_node
from app.agents.graph.progress import parse_progress_marker
from app.agents.graph.routing import (
    INTENTS,
    _message_from_node_input,
    domain_entry_node,
    parse_route_decision,
    route_mapper,
)
from app.agents.graph.route_decision import RouteDecision
from tests.support.fakes.graph import FakeCtx, text_event


def _ev_text(ev) -> str:
    content = getattr(ev, "content", None)
    if content is not None and getattr(content, "parts", None):
        return content.parts[0].text or ""
    return ""


async def _posts_entry_payload(ctx) -> str:
    """Consume the posts_entry async generator and return the classifier payload.

    posts_entry_node yields a progress chip first, then the Event(output=payload);
    we want the payload string from the final output-bearing event.
    """
    events = [ev async for ev in posts_entry_node(ctx, None)]
    for ev in reversed(events):
        out = getattr(ev, "output", None)
        if out:
            return out
    return ""


class TestDomainRouting:
    """The thin root dispatcher: every session routes to POSTS (the Account
    Assistant domain left with account health)."""

    def test_auto_mode_routes_to_posts(self):
        ctx = FakeCtx({"mode": {"name": "Auto", "slug": "auto"}}, [text_event("user", "hi")])
        event = domain_entry_node(ctx, None)
        assert event.actions.route == "POSTS"

    def test_legacy_format_mode_routes_to_posts(self):
        # Format is no longer a session mode (moved to the /app/format tool), but a
        # historical session carrying mode=format must still route to POSTS, never crash.
        ctx = FakeCtx({"mode": {"name": "Format", "slug": "format"}},
                      [text_event("user", "fix this")])
        event = domain_entry_node(ctx, None)
        assert event.actions.route == "POSTS"

    @pytest.mark.parametrize(
        "state",
        [{"surface": "assistant"}, {"mode": {"name": "Assistant", "slug": "assistant"}}],
    )
    def test_a_legacy_assistant_session_routes_to_posts(self, state):
        # Sessions from the retired Account Assistant keep their surface/mode in
        # state; they must take a turn in the posts pipeline, never crash.
        ctx = FakeCtx(state, [text_event("user", "am I shadowbanned?")])
        event = domain_entry_node(ctx, None)
        assert event.actions.route == "POSTS"

    def test_posts_surface_routes_to_posts(self):
        ctx = FakeCtx({"surface": "posts"}, [text_event("user", "write me a post")])
        event = domain_entry_node(ctx, None)
        assert event.actions.route == "POSTS"

    def test_no_mode_defaults_to_posts(self):
        ctx = FakeCtx({}, [text_event("user", "hello")])
        event = domain_entry_node(ctx, None)
        assert event.actions.route == "POSTS"

    def test_domain_entry_stashes_turn_message_and_tail(self):
        """Downstream nodes read state, never the (soon-polluted) event list.
        Uses a posts_wf-authored prior turn (now a conversation author).
        Prior turns carry their own invocation ids, as in real sessions."""
        state = {}
        ctx = FakeCtx(state, [
            text_event("user", "earlier question", invocation_id="inv-0"),
            text_event("posts_wf", "earlier answer", invocation_id="inv-0"),
            text_event("user", "write a post about cats", invocation_id="inv-1"),
        ], invocation_id="inv-1")
        domain_entry_node(ctx, None)
        assert state["_turn_message"] == "write a post about cats"
        assert "earlier question" in state["_turn_tail"]
        assert "earlier answer" in state["_turn_tail"]

    def test_turn_tail_excludes_current_invocation(self):
        """The runner appends THIS turn's user message before domain_entry
        runs; without excluding the current invocation the tail's last line
        duplicated the 'User message:' section in every branch payload."""
        state = {}
        ctx = FakeCtx(state, [
            text_event("user", "how do trends work?", invocation_id="inv-0"),
            text_event("consultant", "they refresh hourly", invocation_id="inv-0"),
            text_event("user", "write a post about coffee", invocation_id="inv-1"),
        ], invocation_id="inv-1")
        domain_entry_node(ctx, None)
        assert state["_turn_message"] == "write a post about coffee"
        assert "how do trends work" in state["_turn_tail"]
        assert "write a post about coffee" not in state["_turn_tail"]


class TestPostsEntry:
    """posts_entry builds the intent_router payload from the current command + a
    short prior-exchange tail (no mode-specific markers)."""

    async def test_payload_carries_current_command(self):
        state = {"mode": {"name": "Auto", "slug": "auto"}, "_turn_message": "hello", "posts": []}
        ctx = FakeCtx(state, [text_event("user", "hello")])
        payload = await _posts_entry_payload(ctx)
        assert "MODE: FORMAT" not in payload
        assert "hello" in payload

    @pytest.mark.parametrize("source, expected", [
        ("idea", "MODE: IDEA\n"),
        ("link", "MODE: LINK\n"),
        ("assist", "MODE: ASSIST\n"),
        (None, "MODE: ASSIST\n"),
        # A Studio input chat picked no surface: its own line, never ASSIST's.
        ("agent", "MODE: AGENT\n"),
    ])
    async def test_payload_identifies_the_selected_creation_or_conversation_mode(self, source, expected):
        # The same question may be post material in an idea project and a request
        # for advice in a Post-assistant project. The classifier needs that fact.
        state = {"studio_source": source, "_turn_message": "A question-shaped draft?", "posts": []}
        payload = await _posts_entry_payload(FakeCtx(state))
        assert payload.startswith(expected)

    async def test_payload_shows_prior_exchange_not_current_turn(self):
        """The classifier payload's RECENT CONVERSATION must carry the PREVIOUS
        exchange (so a follow-up is recognisable) and must NOT echo this turn's
        own user message or the progress chip it just emitted."""
        state = {
            "mode": {"name": "Auto", "slug": "auto"},
            "_turn_message": "now check for android",
            "posts": [],
        }
        events = [
            text_event("user", "how to verify login on desktop", invocation_id="prev"),
            text_event("consultant", "To verify, open Settings > Security ...", invocation_id="prev"),
            # Current turn: the runner-appended user message + the just-yielded chip.
            text_event("user", "now check for android", invocation_id="cur"),
            text_event("posts_wf", "[progress:intent_router]", invocation_id="cur"),
        ]
        ctx = FakeCtx(state, events, invocation_id="cur")
        payload = await _posts_entry_payload(ctx)
        # Prior exchange is present for follow-up detection.
        assert "how to verify login on desktop" in payload
        assert "To verify, open Settings" in payload
        # The chip never leaks into conversation context.
        assert "[progress:intent_router]" not in payload
        # The current command appears once (in CURRENT COMMAND), not duplicated in
        # the RECENT CONVERSATION tail.
        tail_section = payload.split("RECENT CONVERSATION", 1)[1]
        assert "now check for android" not in tail_section


class TestRouteDecisionParsing:
    def test_dict_intent(self):
        intent, _ = parse_route_decision({"intent": "CREATE", "reason": "x"}, INTENTS, "CONSULT")
        assert intent == "CREATE"

    def test_json_string(self):
        intent, _ = parse_route_decision('{"intent": "MANAGE"}', INTENTS, "CONSULT")
        assert intent == "MANAGE"

    def test_unknown_intent_falls_back(self):
        intent, _ = parse_route_decision({"intent": "NONSENSE"}, INTENTS, "CONSULT")
        assert intent == "CONSULT"

    def test_garbage_string_falls_back(self):
        intent, _ = parse_route_decision("complete garbage", INTENTS, "CONSULT")
        assert intent == "CONSULT"

    def test_intent_name_in_free_text_falls_back(self):
        """An intent name among the words of a non-JSON reply decides
        nothing — the turn takes the fallback, never the named intent."""
        raw = "the intent is THREAD_EDIT here"
        intent, reason = parse_route_decision(raw, INTENTS, "CONSULT")
        assert intent == "CONSULT"
        assert reason == f"unparseable router output: {raw!r}"

    def test_cut_off_json_reads_its_intent_field(self):
        intent, _ = parse_route_decision('{"intent": "MANAGE", "reason": "the us', INTENTS, "CONSULT")
        assert intent == "MANAGE"


class TestRouteMapper:
    """route_mapper maps the classifier's intent straight to a graph route —
    CREATE / EDIT / THREAD_EDIT / MANAGE pass through unchanged; CONSULT becomes
    ASSIST (the full consultant) only in Post-assistant / legacy projects."""

    def _ctx_for(self, mode_slug, studio_source="idea"):
        return FakeCtx({
            "mode": {"name": mode_slug.title(), "slug": mode_slug},
            "_turn_message": "my text",
            "studio_source": studio_source,
        })

    @pytest.mark.parametrize("intent", ["ACCOUNT_CHECK", "CONSULT", "CREATE"])
    def test_the_router_decides_account_checks_whatever_the_words(self, intent):
        # No account/check word list overrides it: the router's call stands.
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = "Check my latest posts on my Threads account. Shadowban?"
        assert route_mapper(ctx, {"intent": intent}).actions.route == intent

    @pytest.mark.parametrize("message", ["@oceanvibes", "jane_roe_photo"])
    def test_the_router_decides_a_bare_handle_not_its_shape(self, message):
        """Whether a handle asks for a check is the router's call."""
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = message
        assert route_mapper(ctx, {"intent": "CREATE"}).actions.route == "CREATE"
        assert route_mapper(ctx, {"intent": "ACCOUNT_CHECK"}).actions.route == "ACCOUNT_CHECK"

    def test_account_platform_is_kept_and_reset(self):
        from app.agents.graph.pipeline.account_check import ACCOUNT_PLATFORM_KEY
        ctx = self._ctx_for("auto")
        route_mapper(ctx, {"intent": "ACCOUNT_CHECK", "account_platform": "linkedin"})
        assert ctx.state[ACCOUNT_PLATFORM_KEY] == "linkedin"
        route_mapper(ctx, {"intent": "ACCOUNT_CHECK", "account_platform": "myspace"})
        assert ctx.state[ACCOUNT_PLATFORM_KEY] == ""

    def test_edit_unchanged(self):
        event = route_mapper(self._ctx_for("auto"), {"intent": "EDIT"})
        assert event.actions.route == "EDIT"

    def test_manage_and_thread_unchanged(self):
        assert route_mapper(self._ctx_for("auto"), {"intent": "MANAGE"}).actions.route == "MANAGE"
        ctx = self._ctx_for("auto")
        ctx.state["posts"] = [{"id": "p1", "parts": ["One", "Two"]}]
        assert route_mapper(ctx, {"intent": "THREAD_EDIT"}).actions.route == "THREAD_EDIT"

    def test_second_standalone_post_edit_does_not_take_thread_writer(self):
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = "Rewrite only the second post in Ukrainian."
        ctx.state["posts"] = [
            {"id": "p1", "post": "First", "model": "grok"},
            {"id": "p2", "post": "Second", "model": "chatgpt"},
            {"id": "p3", "post": "Third", "model": "sonnet"},
        ]
        event = route_mapper(ctx, {"intent": "THREAD_EDIT", "reason": "part of a thread"})
        assert event.actions.route == "EDIT"
        assert ctx.state["_turn_intent"] == "EDIT"
        assert event.output == ctx.state["_turn_message"]

    def test_single_post_thread_conversion_keeps_thread_route(self):
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = "Make this a thread"
        ctx.state["posts"] = [{"id": "p1", "post": "First", "model": "chatgpt"}]
        decision = {"intent": "THREAD_EDIT", "thread_structure": True}
        assert route_mapper(ctx, decision).actions.route == "THREAD_EDIT"

    def test_thread_from_the_message_on_an_empty_board_is_create(self):
        # "Turn my text into a thread: <text>" in an empty chat: nothing to split,
        # so the create pipeline writes the thread from the message.
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = "Turn my text into a thread and keep every word: my text"
        ctx.state["posts"] = []
        decision = {"intent": "THREAD_EDIT", "thread_structure": True}
        assert route_mapper(ctx, decision).actions.route == "CREATE"
        assert ctx.state["_turn_intent"] == "CREATE"

    def test_content_thread_edit_on_an_empty_board_stays_edit(self):
        ctx = self._ctx_for("auto")
        ctx.state["posts"] = []
        decision = {"intent": "THREAD_EDIT", "thread_structure": False}
        assert route_mapper(ctx, decision).actions.route == "EDIT"

    def test_threads_the_platform_is_a_content_edit_with_no_thread(self):
        # "Threads" the platform matched the old thread word list (55 of 616 prod
        # messages); the router's thread_structure is false for it.
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = "make it shorter for Threads"
        ctx.state["posts"] = [{"id": "p1", "post": "First", "model": "chatgpt"}]
        decision = {"intent": "THREAD_EDIT", "thread_structure": False}
        assert route_mapper(ctx, decision).actions.route == "EDIT"

    def test_real_thread_edit_keeps_thread_route(self):
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = "Rewrite part 2"
        ctx.state["posts"] = [{"id": "p1", "parts": ["One", "Two"], "model": "chatgpt"}]
        assert route_mapper(ctx, {"intent": "THREAD_EDIT"}).actions.route == "THREAD_EDIT"

    def test_auto_create_stays_create(self):
        event = route_mapper(self._ctx_for("auto"), {"intent": "CREATE"})
        assert event.actions.route == "CREATE"

    @pytest.mark.parametrize("source", ["idea", "agent", "assist"])
    def test_an_image_ask_goes_to_the_image_branch_in_every_chat(self, source):
        """"make an image of a coffee shop", "change the image on post 2" — the
        router's IMAGE reaches the image planner, whatever the chat's surface."""
        ctx = self._ctx_for("auto", studio_source=source)
        ctx.state["posts"] = [{"id": "p1", "post": "Tea."}]
        event = route_mapper(ctx, {"intent": "IMAGE", "accepts_offer": True})
        assert event.actions.route == "IMAGE"
        assert ctx.state["_turn_intent"] == "IMAGE"
        assert event.output == "my text"

    def test_an_image_ask_never_regenerates_posts(self):
        """"Regenerate the image" with the router's regenerate ids still set: no post is
        archived and rewritten — the ids are a CREATE's alone."""
        from app.agents.graph.pipeline.regeneration import REGENERATE_IDS_KEY

        ctx = self._ctx_for("auto")
        ctx.state["posts"] = [{"id": "p1", "post": "Tea."}]
        event = route_mapper(ctx, {"intent": "IMAGE", "regenerate_post_ids": ["p1"]})
        assert event.actions.route == "IMAGE"
        assert not ctx.state.get(REGENERATE_IDS_KEY)

    def test_the_router_prompt_separates_images_from_writing_and_editing(self):
        from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION as prompt
        assert "IMAGE" in INTENTS and "IMAGE" in RouteDecision.model_fields["intent"].annotation.__args__
        assert '- IMAGE — the user wants an image MADE or CHANGED' in prompt
        assert 'a request to WRITE a post with an image ("write a post about tea with an image") is\n  CREATE' in prompt
        assert '("rewrite post 2 and refresh its image") is EDIT' in prompt
        assert "Photos with a request to MAKE AN IMAGE from or like them" in prompt

    @pytest.mark.parametrize("source", ["idea", "link", "draft"])
    def test_consult_in_generation_projects_goes_to_the_studio_reply(self, source):
        """idea / link / draft are pure generation: conversation gets the tool-less
        studio_reply, never the consultant with web / KB / post history."""
        ctx = self._ctx_for("auto", studio_source=source)
        event = route_mapper(ctx, {"intent": "CONSULT"})
        assert event.actions.route == "CONSULT"
        assert ctx.state["_turn_intent"] == "CONSULT"

    @pytest.mark.parametrize("source", ["agent", "assist", None])
    def test_consult_in_assist_and_legacy_projects_goes_to_the_consultant(self, source):
        """A Studio input chat, the Post assistant card — and sessions created before
        the cards existed, which were built on the consultant — get the full
        consultant (ASSIST)."""
        state = {"mode": {"name": "Auto", "slug": "auto"}, "_turn_message": "my text"}
        if source is not None:
            state["studio_source"] = source
        ctx = FakeCtx(state)
        event = route_mapper(ctx, {"intent": "CONSULT"})
        assert event.actions.route == "ASSIST"
        assert ctx.state["_turn_intent"] == "ASSIST"

    @pytest.mark.parametrize("source", ["agent", "assist"])
    def test_assist_only_rewrites_consult(self, source):
        """ASSIST is a conversation arm: an explicit CREATE in a Post-assistant
        project or a Studio input chat still takes the fast path into the pipeline."""
        event = route_mapper(self._ctx_for("auto", studio_source=source), {"intent": "CREATE"})
        assert event.actions.route == "CREATE"

    @pytest.mark.parametrize("message", ["write it", "напиши його", "the second one"])
    def test_an_accepted_offer_in_idea_project_overrides_consult(self, message):
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = message
        event = route_mapper(ctx, {"intent": "CONSULT", "accepts_offer": True})
        assert event.actions.route == "CREATE"
        assert ctx.state["_turn_intent"] == "CREATE"
        assert event.output == message

    @pytest.mark.parametrize("message", ["write it", "Don't write it", "What does 'write it' mean?"])
    def test_no_accepted_offer_keeps_consult_whatever_the_words(self, message):
        ctx = self._ctx_for("auto")
        ctx.state["_turn_message"] = message
        assert route_mapper(ctx, {"intent": "CONSULT", "accepts_offer": False}).actions.route == "CONSULT"

    @pytest.mark.parametrize("source", ["agent", "assist"])
    def test_assist_mode_write_acceptance_still_uses_consultant_handoff(self, source):
        ctx = self._ctx_for("auto", studio_source=source)
        ctx.state["_turn_message"] = "write it"
        ctx.state["_turn_tail"] = (
            "User: I built a game engine in C++ and SDL3 and want to discuss it.\n"
            "Assistant: I can write a post about your game engine. Say write it."
        )
        assert route_mapper(ctx, {"intent": "CONSULT", "accepts_offer": True}).actions.route == "ASSIST"

    def test_assist_language_correction_of_board_posts_routes_edit(self):
        """A Post-assistant project's "these should be in <language>" changes the
        posts on the board: EDIT reaches the edit planner (translate or rewrite), never the
        consultant's hand-off to a fresh CREATE run."""
        ctx = self._ctx_for("auto", studio_source="assist")
        ctx.state["_turn_message"] = "These should be in English, they keep coming out in Spanish."
        ctx.state["posts"] = [{"id": "p1", "post": "uno"}, {"id": "p2", "post": "dos"}]
        ctx.state["_turn_tail"] = "User: 2\nAssistant: Here are two posts."
        assert route_mapper(ctx, {"intent": "EDIT"}).actions.route == "EDIT"
        assert ctx.state["_turn_intent"] == "EDIT"

    def test_router_prompt_limits_the_assist_exception_to_go_aheads(self):
        from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION as prompt
        assert '"these should be in <language>"' in prompt
        assert "MODE: ASSIST and MODE: AGENT too: the accepted-offer exception below never covers it" in prompt

    def test_router_prompt_names_the_studio_input_mode(self):
        from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION as prompt
        assert "MODE: AGENT is one chat for everything: it assumes neither post material nor conversation" in prompt
        assert 'when the input starts with "MODE: ASSIST" or "MODE: AGENT"' in prompt


class TestFindUrl:
    def test_finds_url(self):
        assert find_url("check https://example.com/a?b=1 please") == "https://example.com/a?b=1"

    def test_strips_trailing_punctuation(self):
        assert find_url("see https://example.com/post.") == "https://example.com/post"

    def test_no_url(self):
        assert find_url("no links here") == ""

    def test_closing_paren_is_not_part_of_the_url(self):
        """Users paste links inside parentheses. A trailing ')' would be sent to
        the extractor verbatim and 404 the whole CREATE-from-link turn."""
        assert find_url("see (https://a.io/x)") == "https://a.io/x"

    def test_first_url_wins(self):
        """link_context extracts exactly one link; which one is a behavioural
        choice the planner payload depends on."""
        assert find_url("a https://b.io b https://c.io") == "https://b.io"


class TestMessageFromNodeInput:
    """node_input is the ONLY authoritative source of this turn's text (an event
    scan returns turn 1's message once any single_turn agent has run), so every
    shape the Runner can hand it must degrade to a usable string."""

    @pytest.mark.parametrize(
        "node_input, expected",
        [
            (None, ""),
            ("", ""),
            ("  hi  ", "hi"),
        ],
    )
    def test_scalar_inputs(self, node_input, expected):
        assert _message_from_node_input(node_input) == expected

    def test_thought_parts_are_dropped_and_text_parts_joined(self):
        """A thinking model's Content carries thought parts; relaying them would
        put the model's private reasoning into the classifier payload."""
        content = types.Content(
            role="user",
            parts=[
                types.Part(text="first"),
                types.Part(text="internal reasoning", thought=True),
                types.Part(text="second"),
            ],
        )
        assert _message_from_node_input(content) == "first\nsecond"

    def test_empty_parts_list_is_empty_string(self):
        content = types.Content(role="user", parts=[])
        assert _message_from_node_input(content) == ""


class TestDomainEntryTurnStash:
    """domain_entry_node is the only place per-turn state is established. Every
    assertion here is a cross-turn leak that is invisible in a single-turn test."""

    def test_node_input_beats_a_stale_event_scan(self):
        """Turn 2+: session.events still ends with turn 1's user message (ADK
        appends crafted node inputs after it). Preferring node_input is what
        stops the whole turn being planned against the previous message."""
        state = {}
        ctx = FakeCtx(
            state,
            [text_event("user", "turn 1 text", invocation_id="inv-0")],
            invocation_id="inv-1",
        )
        domain_entry_node(ctx, "turn 2 text")
        assert state["_turn_message"] == "turn 2 text"

    def test_per_turn_signals_are_reset(self):
        """external_apis / _noop drive billing and the enrichment badge. Carrying
        turn 1's values forward bills or discounts turn 2 wrongly."""
        state = {"external_apis": ["web_search"], "_noop": True}
        ctx = FakeCtx(state, [text_event("user", "hi")])
        domain_entry_node(ctx, "hi")
        assert state["external_apis"] == []
        assert state["_noop"] is False

    def test_previous_turn_web_search_is_cleared(self):
        """A plain turn after a search turn has no sources: the session detail
        and the admin chat read _web_search_sources straight from state, so a
        leftover shows the last search's sources on an unrelated turn."""
        state = {"_web_search_result": "Findings", "_web_search_sources": ["https://a.io"]}
        ctx = FakeCtx(state, [text_event("user", "hi")])
        domain_entry_node(ctx, "hi")
        assert state["_web_search_result"] == ""
        assert state["_web_search_sources"] == []

    def test_previous_turn_kb_sources_are_flushed_into_the_log(self):
        """Each answer keeps its OWN Sources pill: the previous turn's sources
        must move into _kb_sources_log WITH their timestamp before the clear,
        or the earlier answer silently loses its citations."""
        prev = [{"source_id": "s1", "title": "Doc", "url": "https://a.io"}]
        state = {"_kb_sources": prev, "_kb_sources_ts": 1.0}
        ctx = FakeCtx(state, [text_event("user", "hi")])
        domain_entry_node(ctx, "hi")
        assert state["_kb_sources_log"] == [{"sources": prev, "ts": 1.0}]
        assert state["_kb_sources"] == []
        assert state["_kb_sources_ts"] is None

    @pytest.mark.parametrize("prev", [[], None])
    def test_empty_kb_sources_append_nothing(self, prev):
        """An empty flush would pad the log with blank entries, and the response
        layer binds log entries to answers positionally by timestamp."""
        state = {"_kb_sources": prev, "_kb_sources_log": [{"sources": ["x"], "ts": 0.5}]}
        ctx = FakeCtx(state, [text_event("user", "hi")])
        domain_entry_node(ctx, "hi")
        assert state["_kb_sources_log"] == [{"sources": ["x"], "ts": 0.5}]

    def test_enrichment_allowed_is_never_reset(self):
        """_enrichment_allowed is seeded PRE-dispatch by the route; resetting it
        here would silently re-enable paid web search for a capped user."""
        state = {"_enrichment_allowed": False}
        ctx = FakeCtx(state, [text_event("user", "hi")])
        domain_entry_node(ctx, "hi")
        assert state["_enrichment_allowed"] is False

    @pytest.mark.parametrize(
        "mode, expected",
        [
            ({"slug": "assistant"}, "POSTS"),            # retired assistant, slug only
            ({"name": "assistant"}, "POSTS"),            # retired assistant, name only
            ({"slug": "auto", "name": "Auto"}, "POSTS"),
            ("auto", "POSTS"),                           # legacy plain-string mode
            (None, "POSTS"),
        ],
    )
    def test_mode_shapes_route_without_raising(self, mode, expected):
        """Session state is user data written by several app versions; a mode
        shape this node cannot read must degrade to POSTS, never 500 the turn."""
        state = {} if mode is None else {"mode": mode}
        ctx = FakeCtx(state, [text_event("user", "hi")])
        assert domain_entry_node(ctx, "hi").actions.route == expected


class TestRouteDecisionTolerance:
    """The router's structured output is not guaranteed — parse_route_decision is
    the only thing between a malformed reply and an exploding turn."""

    def test_route_decision_instance(self):
        intent, reason = parse_route_decision(RouteDecision(intent="EDIT"), INTENTS, "CONSULT")
        assert (intent, reason) == ("EDIT", "")

    @pytest.mark.parametrize(
        "raw, type_name",
        [('"CREATE"', "str"), ("[1,2]", "list"), (42, "int")],
    )
    def test_non_dict_payloads_fall_back_to_consult(self, raw, type_name):
        """Pins today's behaviour: valid JSON that is not an object (a bare
        scalar, a list) is NOT mined for an intent — it falls back to CONSULT.
        A "tolerant parsing" change here silently reroutes real traffic."""
        intent, reason = parse_route_decision(raw, INTENTS, "CONSULT")
        assert intent == "CONSULT"
        assert reason == f"unexpected router output type {type_name}"


class TestRouteMapperPayload:
    """route_mapper decides what text each branch actually receives."""

    @pytest.mark.parametrize("intent", ["CREATE", "EDIT", "THREAD_EDIT", "MANAGE"])
    def test_action_branches_get_the_raw_user_message(self, intent):
        """The action branches build their own context from state; handing them
        anything but the verbatim message makes the planner plan the wrapper."""
        state = {"_turn_message": "make it shorter", "_turn_tail": "(no prior conversation)"}
        event = route_mapper(FakeCtx(state), {"intent": intent})
        assert event.output == "make it shorter"

    def test_consult_payload_leads_with_the_cited_sources_digest(self):
        """"where did you get this?" must be answerable from the digest — without
        it the consultant re-runs a paid KB search to re-attribute its own claim."""
        state = {
            "_turn_message": "what was your source?",
            "_turn_tail": "(no prior conversation)",
            "_kb_sources_log": [
                {"sources": [{"source_id": "s1", "title": "Growth guide",
                              "url": "https://a.io/g"}], "ts": 1.0}
            ],
        }
        event = route_mapper(FakeCtx(state), {"intent": "CONSULT"})
        # The posts domain prepends the board so the agent can discuss the posts.
        assert event.output.startswith("Posts on the board:\n(none — no post has been written")
        assert "Never refer to a draft" in event.output
        assert "## Sources cited earlier in this conversation" in event.output
        assert "https://a.io/g" in event.output
        assert event.output.endswith("User message: what was your source?")

    @pytest.mark.parametrize("source,route", [("idea", "CONSULT"), ("assist", "ASSIST")])
    def test_both_conversation_arms_see_the_board(self, source, route):
        """Feedback on "the second one" is only possible if the agent sees the posts;
        the consultant payload alone (used by the Account Assistant) carries no board."""
        state = {
            "_turn_message": "which one is stronger?",
            "_turn_tail": "(no prior conversation)",
            "studio_source": source,
            "posts": [
                {"id": "p1", "post": "First option about pricing", "post_type": "one_liner"},
                {"id": "p2", "post": "Second option about pricing", "post_type": "one_liner"},
            ],
        }
        event = route_mapper(FakeCtx(state), {"intent": "CONSULT"})
        assert event.actions.route == route
        assert event.output.startswith("Posts on the board:\n")
        assert "p1" in event.output and "p2" in event.output
        assert event.output.endswith("User message: which one is stronger?")
        assert "no post has been written" not in event.output

    @pytest.mark.parametrize("source,route", [("idea", "CONSULT"), ("assist", "ASSIST")])
    def test_empty_board_is_explicit_in_both_conversation_arms(self, source, route):
        state = {"_turn_message": "Can you improve its hook?", "studio_source": source, "posts": []}

        event = route_mapper(FakeCtx(state), {"intent": "CONSULT"})

        assert event.actions.route == route
        assert "no post has been written in this project yet" in event.output
        assert "Never refer to a draft" in event.output


class TestPostsEntryStructureOnly:
    """`build_posts_summary(structure_only=True)` being *correct* is tested in
    test_graph_summaries.py. This pins the CALL SITE: `posts_entry_node` is the
    only caller that must pass the flag, and flipping it there leaves every
    summaries test green while the intent router starts reading post bodies —
    which is what makes "remove it" classify as CREATE off an old post's story."""

    async def test_no_post_body_reaches_the_classifier_payload(self):
        state = {
            "_turn_message": "remove it",
            "posts": [
                {"id": "p1", "model": "sonnet",
                 "post": "The day I quit my job and moved to Lisbon was terrifying."},
                {"id": "t1", "model": "sonnet", "post": "hook line",
                 "parts": ["hook line", "middle", "payoff"]},
            ],
            "selected_post_id": "p1",
        }
        payload = await _posts_entry_payload(FakeCtx(state))
        assert "moved to Lisbon" not in payload
        assert "hook line" not in payload
        assert "part 1:" not in payload
        # What the router IS allowed to see: counts, ids and the selection.
        assert "Active posts (2):" in payload
        assert "[SELECTED]" in payload
        assert "THREAD (3 parts)" in payload
        assert "remove it" in payload


class TestPostsEntryChipOrder:
    async def test_chip_is_yielded_before_the_payload(self):
        """The chip must precede the classifier round-trip, or the user stares at
        an idle UI for the router's latency; and it must be a separate event so
        the payload never renders as a chat bubble."""
        state = {"_turn_message": "hello", "posts": []}
        events = [ev async for ev in posts_entry_node(FakeCtx(state), None)]
        assert len(events) == 2
        assert parse_progress_marker(_ev_text(events[0])) == "intent_router"
        assert events[0].output is None
        assert "hello" in events[1].output


class TestReplyLanguage:
    """The router names the command's language; route_mapper keeps it in state
    for finalize's localized replies."""

    def _ctx(self, **state):
        return FakeCtx({"mode": {"slug": "auto"}, "_turn_message": "напиши пост про каву", **state})

    def test_router_language_is_stored(self):
        ctx = self._ctx()
        route_mapper(ctx, RouteDecision(intent="CREATE", reply_language="Ukrainian"))
        assert ctx.state["_reply_language"] == "Ukrainian"

    def test_json_string_output_is_read_too(self):
        ctx = self._ctx()
        route_mapper(ctx, '{"intent": "CREATE", "reply_language": "Spanish"}')
        assert ctx.state["_reply_language"] == "Spanish"

    @pytest.mark.parametrize("decision", [
        {"intent": "CREATE"},
        {"intent": "CREATE", "reply_language": ""},
        {"intent": "CREATE", "reply_language": "x" * 41},
        "CREATE",
    ], ids=["absent", "empty", "a-sentence", "unparseable"])
    def test_a_turn_with_no_language_keeps_the_previous_one(self, decision):
        ctx = self._ctx(_reply_language="Ukrainian")
        route_mapper(ctx, decision)
        assert ctx.state["_reply_language"] == "Ukrainian"

    def test_never_set_means_no_key(self):
        ctx = self._ctx()
        route_mapper(ctx, {"intent": "CREATE"})
        assert "_reply_language" not in ctx.state

    # A button sends our fixed label ("Recreate" on a pt chat's
    # English UI); the intent field, not the label's words, decides.
    @pytest.mark.parametrize("intent", ["recreate", "translate", "archive_posts"])
    def test_a_button_turn_keeps_the_kept_language(self, intent):
        ctx = self._ctx(
            _reply_language="Portuguese", _turn_message="Recreate", _turn_button_intent=intent,
        )
        route_mapper(ctx, RouteDecision(intent="CREATE", reply_language="English"))
        assert ctx.state["_reply_language"] == "Portuguese"
        assert ctx.state["_turn_reply_language"] == ""

    def test_a_button_as_the_first_turn_takes_the_routers_read(self):
        ctx = self._ctx(_turn_message="Recreate", _turn_button_intent="recreate")
        route_mapper(ctx, RouteDecision(intent="CREATE", reply_language="English"))
        assert ctx.state["_reply_language"] == "English"
        assert ctx.state["_turn_reply_language"] == "English"

    @pytest.mark.parametrize("intent", [None, ""])
    def test_a_typed_turn_still_switches_the_language(self, intent):
        ctx = self._ctx(
            _reply_language="Portuguese", _turn_message="write a post", _turn_button_intent=intent,
        )
        route_mapper(ctx, RouteDecision(intent="CREATE", reply_language="English"))
        assert ctx.state["_reply_language"] == "English"
        assert ctx.state["_turn_reply_language"] == "English"

    def test_router_schema_asks_for_it(self):
        assert RouteDecision(intent="CREATE").reply_language == ""
        assert "reply_language" in RouteDecision.model_json_schema()["properties"]


class TestDeleteByOrdinalAfterArchiveListing:
    """"…" right after the archived listing, with an active
    post on the board, was read as a thread-part edit and answered "there is no
    third post". The router now SEES that the previous reply was the listing (a
    payload line from the structured flag) and decides; no word list reroutes it."""

    def _ctx(self, message, prev_listing=True, posts=None):
        return FakeCtx({
            "mode": {"name": "Auto", "slug": "auto"},
            "studio_source": "idea",
            "_turn_message": message,
            "_prev_reply_about_archive": prev_listing,
            "posts": posts if posts is not None else [{"id": "p1", "post": "Active"}],
        }, [text_event("user", message)])

    async def test_the_router_is_told_the_previous_reply_was_the_listing(self):
        payload = await _posts_entry_payload(self._ctx("видали третій"))
        assert "THE PREVIOUS REPLY LISTED THE ARCHIVED POSTS" in payload

    async def test_no_line_without_the_listing(self):
        payload = await _posts_entry_payload(self._ctx("видали третій", prev_listing=False))
        assert "LISTED THE ARCHIVED POSTS" not in payload

    @pytest.mark.parametrize("intent", ["MANAGE", "THREAD_EDIT", "CREATE"])
    def test_the_router_decision_stands(self, intent):
        ctx = self._ctx("видали третій", posts=[{"id": "p1", "parts": ["One", "Two", "Three"]}])
        assert route_mapper(ctx, {"intent": intent}).actions.route == intent

    def test_domain_entry_shifts_the_flag_to_the_next_turn(self):
        ctx = FakeCtx({"surface": "posts", "_reply_about_archive": True},
                      [text_event("user", "видали третій")])
        domain_entry_node(ctx, None)
        assert ctx.state["_prev_reply_about_archive"] is True
        assert ctx.state["_reply_about_archive"] is False
        domain_entry_node(ctx, None)
        assert ctx.state["_prev_reply_about_archive"] is False


def test_router_prompt_sends_write_and_place_to_create_not_schedule():
    """"write three posts about tea and put them in my free slots" names free slots,
    which the CALENDAR tier sent to SCHEDULE — a branch that acts on existing posts only
    and never reaches create_place. The prompt carves write-and-place out to CREATE."""
    from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION as prompt

    calendar_tier = prompt.split("2. CALENDAR.")[1].split("3. WHOLE-POST REMOVAL")[0]
    assert "write NEW posts and place them" in calendar_tier and "→ CREATE" in calendar_tier
    assert "SCHEDULE acts only on posts that already exist" in prompt


class TestAnEditButtonPhotoIsAnImageEdit:
    """Edit with AI on an uploaded post image + "make it warmer" was read as a text
    edit. The composer sends that photo's id (``image_defaults.edit_photo_id``); sent with the
    message, the turn is IMAGE unless the router's ``text_only`` says the words are about text."""

    def _state(self, sent=True, edit_id="ph1"):
        from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY
        from app.services.chat_attachments import registry

        return {
            "_turn_message": "make it warmer", "posts": [{"id": "a", "post": "Tea."}],
            registry.REGISTRY_KEY: [{"n": 1, "id": "ph1", "url": "u"}],
            registry.TURN_META_KEY: {"photos": ["ph1"] if sent else []},
            TURN_IMAGE_DEFAULTS_KEY: {"model": None, "aspect": None, "target": None, "edit_photo_id": edit_id},
        }

    def test_the_words_change_the_image(self):
        ctx = FakeCtx(self._state())
        assert route_mapper(ctx, {"intent": "EDIT"}).actions.route == "IMAGE"

    def test_text_only_words_stay_a_text_edit(self):
        ctx = FakeCtx(self._state())
        assert route_mapper(ctx, {"intent": "EDIT", "text_only": True}).actions.route == "EDIT"

    def test_a_removed_or_absent_edit_photo_changes_nothing(self):
        assert route_mapper(FakeCtx(self._state(sent=False)), {"intent": "EDIT"}).actions.route == "EDIT"
        assert route_mapper(FakeCtx(self._state(edit_id=None)), {"intent": "EDIT"}).actions.route == "EDIT"
        assert route_mapper(FakeCtx(self._state(edit_id="other")), {"intent": "EDIT"}).actions.route == "EDIT"

    def test_the_router_is_told_which_photo_came_from_the_edit_button(self):
        from app.agents.graph.posts_workflow import _edit_photo_line

        assert _edit_photo_line(self._state()).startswith("PHOTO 1 OF THIS TURN came from an image's Edit button")
        assert _edit_photo_line(self._state(sent=False)) == ""

"""Graph engine: the context builders every node input is assembled from.

`summaries.py` is the only thing standing between session state and the prompts
of five LLM nodes. Its two failure modes are silent and expensive: leaking post
BODIES into the intent router (which then classifies "remove it" as CREATE
because an old post contains a story), and truncating/dropping turns so a
follow-up loses the exchange it follows up on.

Split out of `test_graph_routing.py` on the 500-line rule; the routing file keeps
the node-level cases, this one owns `summaries.py` + `build_config_summary`.
"""

import re
from types import SimpleNamespace

import pytest

from app.agents.graph.summaries import (
    build_config_summary,
    build_conversation_tail,
    build_posts_summary,
    get_current_user_message,
)
from tests.support.fakes.graph import FakeCtx, text_event


def _session(*events, invocation_id="inv-1"):
    return FakeCtx(events=list(events), invocation_id=invocation_id).session


class TestConversationTail:
    def test_window_keeps_the_newest_turns_in_oldest_first_order(self):
        """The tail is read by an LLM as a transcript: reversed order reads as
        the assistant answering before it was asked, and an off-by-one window
        drops the exchange a "now for android"-style follow-up refers to."""
        events = []
        for i in range(1, 11):
            events.append(text_event("user", f"user turn {i}", invocation_id=f"inv-{i}"))
            events.append(text_event("consultant", f"answer {i}", invocation_id=f"inv-{i}"))
        tail = build_conversation_tail(_session(*events), max_turns=4)
        assert tail.splitlines() == [
            "User: user turn 9",
            "Assistant: answer 9",
            "User: user turn 10",
            "Assistant: answer 10",
        ]

    def test_events_none_is_not_an_error(self):
        """A brand-new ADK session has `events=None`, not `[]` — the first turn
        of every conversation goes through this branch."""
        assert build_conversation_tail(SimpleNamespace(events=None)) == "(no prior conversation)"

    def test_all_scoped_events_yield_the_no_history_placeholder(self):
        """Scoped events are per-writer crafted briefs. If they counted as
        conversation, parallel writer briefs would be replayed to the router."""
        session = _session(
            text_event("user", "brief for post 0", isolation_scope="post0-try1"),
            text_event("writer_sonnet", "post text", isolation_scope="post0-try1"),
        )
        assert build_conversation_tail(session) == "(no prior conversation)"

    def test_long_turn_is_truncated_to_500_chars(self):
        """The tail rides in every node payload; an unbounded turn (a user
        pasting a 5k-char draft) would multiply token cost across five nodes."""
        long_text = "x" * 800
        tail = build_conversation_tail(_session(text_event("user", long_text)))
        assert tail == "User: " + "x" * 500

    def test_crafted_user_events_are_skipped(self):
        """A single_turn node's crafted input is appended as a bare user event.
        Replaying it would feed a node's own prompt back as "what the user said"."""
        tail = build_conversation_tail(_session(
            text_event("user", "hello"),
            text_event("user", "Session config: crafted payload", invocation_id=""),
        ))
        assert "hello" in tail
        assert "crafted payload" not in tail

    def test_internal_authors_are_filtered(self):
        """CONVERSATION_AUTHORS is an ALLOW-list: an author missing from it is
        dropped silently. Router/planner chatter is JSON — replaying it teaches
        the next turn's router to answer in JSON."""
        tail = build_conversation_tail(_session(
            text_event("user", "hello"),
            text_event("intent_router", '{"intent": "CONSULT"}'),
            text_event("consultant", "hi there"),
        ))
        assert "hello" in tail
        assert "hi there" in tail
        assert "intent" not in tail

    def test_current_invocation_is_excluded(self):
        """The runner appends THIS turn's message before any node runs, so
        without the filter a max_turns=2 window shows this turn twice and the
        prior exchange a follow-up refers to disappears."""
        tail = build_conversation_tail(
            _session(
                text_event("user", "prior question", invocation_id="prev"),
                text_event("consultant", "prior answer", invocation_id="prev"),
                text_event("user", "current message", invocation_id="cur"),
            ),
            max_turns=2,
            exclude_invocation_id="cur",
        )
        assert "prior question" in tail
        assert "prior answer" in tail
        assert "current message" not in tail

    def test_progress_chips_are_never_conversation(self):
        tail = build_conversation_tail(_session(
            text_event("user", "hello"),
            text_event("posts_wf", "[progress:intent_router]"),
            text_event("consultant", "real answer"),
        ))
        assert "hello" in tail
        assert "real answer" in tail
        assert "progress" not in tail

    def test_subworkflow_finalize_counts_as_the_assistant(self):
        """A Workflow authors its FunctionNode events with its OWN name, so
        "Created!" arrives as `posts_wf`. Missing from CONVERSATION_AUTHORS it
        would starve every later turn of what the assistant actually did."""
        tail = build_conversation_tail(_session(
            text_event("user", "make a post"),
            text_event("posts_wf", "Created!"),
        ))
        assert "make a post" in tail
        assert "Created!" in tail


class TestCurrentUserMessage:
    def test_only_crafted_and_scoped_events_yield_empty(self):
        """Crafted node inputs are appended as bare user-role events. Returning
        one would make domain_entry_node plan the turn from a node's own prompt."""
        session = _session(
            text_event("user", "unscoped crafted input", invocation_id=""),
            text_event("user", "scoped crafted input",
                       isolation_scope="post0-try1", invocation_id=""),
        )
        assert get_current_user_message(session) == ""

    def test_the_real_message_wins_over_later_crafted_ones(self):
        """Events are scanned newest-first, so the crafted inputs sit AFTER the
        real message. Only the invocation_id/scope filters keep the real one."""
        session = _session(
            text_event("user", "real message"),
            text_event("user", "unscoped crafted input", invocation_id=""),
            text_event("user", "scoped crafted input",
                       isolation_scope="post0-try1", invocation_id=""),
        )
        assert get_current_user_message(session) == "real message"


class TestPostsSummaryStructureOnly:
    """structure_only is what the intent router sees. Any body text here is a
    misroute waiting to happen — "remove it" reads as CREATE when an old post
    body contains a story."""

    def test_no_body_text_or_parts_leak(self):
        state = {
            "posts": [
                {"id": "p1", "model": "sonnet", "post": "a long confession " * 30},
                {"id": "t1", "model": "sonnet", "post": "hook line",
                 "parts": ["hook line", "middle", "payoff"]},
            ],
            "selected_post_id": "t1",
        }
        summary = build_posts_summary(state, structure_only=True)
        assert "a long confession" not in summary
        assert "hook line" not in summary
        assert "part 1:" not in summary
        # Counts + selection are exactly what the router is allowed to see.
        assert "Active posts (2):" in summary
        assert "[1] id=p1 model=sonnet" in summary
        assert "THREAD (3 parts) [SELECTED]" in summary


class TestPostsSummaryText:
    def test_full_text_renders_every_part_untruncated(self):
        """The edit/thread planners work from state, never chat history — a
        truncated part would be rewritten into the post as truncated."""
        parts = [f"part {i} " + "z" * 200 for i in range(1, 5)]
        state = {"posts": [{"id": "t1", "model": "sonnet", "post": parts[0], "parts": parts}]}
        summary = build_posts_summary(state, full_text=True)
        for i, part in enumerate(parts, 1):
            assert f"    part {i}: {part}" in summary

    def test_default_mode_truncates_body_at_150_chars(self):
        body = "abcdefghij" * 40  # 400 chars
        state = {"posts": [{"id": "p1", "model": "sonnet", "post": body}]}
        summary = build_posts_summary(state)
        assert body[:150] in summary
        assert body[:151] not in summary

    def test_selection_and_thread_markers_are_rendered(self):
        """The [SELECTED] marker plus the CRITICAL scoping line are the ONLY
        way the router/planner learns a generic "make it shorter" targets one
        post; without them a selection silently applies to every post."""
        state = {
            "posts": [
                {"id": "p1", "model": "sonnet", "post": "first post text"},
                {"id": "p2", "model": "sonnet", "post": "part one",
                 "parts": ["part one", "part two"], "is_thread": True},
            ],
            "selected_post_id": "p1",
        }
        summary = build_posts_summary(state)
        assert "[SELECTED]" in summary
        assert "THREAD (2 parts)" in summary
        assert "applies ONLY to this selected post" in summary
        assert "CRITICAL" in summary

    def test_no_posts_says_so_explicitly(self):
        summary = build_posts_summary({"posts": []})
        assert "No active posts" in summary
        assert "No selection" in summary

    def test_legacy_model_slug_is_normalized(self):
        """Sessions persist the slug that wrote the post. An un-normalized
        legacy slug reaches _get_config, which silently falls back to sonnet —
        the summary would name a model that no longer exists."""
        state = {"posts": [{"id": "p1", "model": "opus-4-6", "post": "hi"}]}
        summary = build_posts_summary(state)
        assert "model=opus " in summary or "model=opus:" in summary
        assert "opus-4-6" not in summary


class TestPostsSummaryLength:
    """A reply agent asked "which is shortest?" compared 150-char previews and
    named a 256-char post over a 180-char one. Each line carries the post's length as
    its platform counts it; the preview stays 150 characters."""

    def test_each_line_carries_its_length_and_keeps_the_150_preview(self):
        long_body = "abcdefghij" * 25  # 250
        state = {"posts": [
            {"id": "p1", "model": "sonnet", "post": long_body},
            {"id": "p2", "model": "sonnet", "post": "short one"},
        ]}
        summary = build_posts_summary(state)
        assert f"[1] id=p1 model=sonnet chars=250: {long_body[:150]}…" in summary
        assert long_body[:151] not in summary
        assert "[2] id=p2 model=sonnet chars=9: short one\n" in summary + "\n"
        assert "short one…" not in summary

    def test_length_is_x_weighted_on_an_x_account(self):
        text = "see https://example.com/a/very/long/path/that/is/long 🙂"
        state = {"social_connection_platform": "x",
                 "posts": [{"id": "p1", "model": "sonnet", "post": text}]}
        # 4 ("see ") + 23 (link) + 1 (space) + 2 (emoji)
        assert "chars=30:" in build_posts_summary(state)
        assert "X: weighted count" in build_posts_summary(state)

    def test_thread_gives_each_part_and_the_total(self):
        parts = ["a" * 200, "b" * 40, "c" * 7]
        state = {"posts": [{"id": "t1", "model": "sonnet", "post": parts[0], "parts": parts}],
                 "selected_post_id": "t1"}
        summary = build_posts_summary(state)
        assert ("[1] id=t1 model=sonnet THREAD (3 parts) chars=200+40+7 (total 247) [SELECTED]: "
                f"{'a' * 150}…") in summary
        assert "b" * 40 not in summary
        full = build_posts_summary(state, full_text=True)
        assert "THREAD (3 parts) chars=200+40+7 (total 247) [SELECTED]\n    part 1: " in full
        assert "…" not in full

    def test_line_prefix_and_router_view_unchanged(self):
        """Planners and the router resolve posts by `[i] id=<id>`; the router sees
        no body, so no length legend either."""
        state = {"posts": [{"id": "p1", "model": "sonnet", "post": "hello"}]}
        assert re.search(r"^\[1\] id=p1 ", build_posts_summary(state), re.M)
        structure = build_posts_summary(state, structure_only=True)
        assert "chars=" not in structure
        assert structure.endswith("[1] id=p1 model=sonnet")

    def test_by_length_line_ranks_shortest_first_with_thread_totals(self):
        """Round 2: with close counts (252/194/209) the model named the wrong
        post first; the order is computed here, not left to it."""
        state = {"posts": [
            {"id": "p1", "post": "a" * 252},
            {"id": "t2", "post": "b" * 100, "parts": ["b" * 100, "c" * 94]},  # total 194
            {"id": "p3", "post": "d" * 209},
        ]}
        lines = build_posts_summary(state).splitlines()
        assert lines[-1] == "By length, shortest first: [2] 194, [3] 209, [1] 252"
        full = build_posts_summary(state, full_text=True).splitlines()
        assert full[-1] == "By length, shortest first: [2] 194, [3] 209, [1] 252"

    def test_by_length_ties_keep_card_order(self):
        state = {"posts": [{"id": f"p{i}", "post": text} for i, text in
                           enumerate(["x" * 50, "y" * 20, "z" * 50, "w" * 20], 1)]}
        assert build_posts_summary(state).endswith(
            "By length, shortest first: [2] 20, [4] 20, [1] 50, [3] 50"
        )

    def test_by_length_absent_for_one_post_and_for_the_router(self):
        one = {"posts": [{"id": "p1", "post": "hello"}]}
        assert "By length, shortest first" not in build_posts_summary(one)
        two = {"posts": [{"id": "p1", "post": "hello"}, {"id": "p2", "post": "hi"}]}
        assert "By length, shortest first: [2] 2, [1] 5" in build_posts_summary(two)
        assert "By length" not in build_posts_summary(two, structure_only=True)

    def test_legend_says_the_user_sees_no_bracket_label(self):
        summary = build_posts_summary({"posts": [{"id": "p1", "post": "x"}]})
        assert "no [n] label" in summary


class TestConfigSummary:
    @pytest.mark.parametrize(
        "state, expected",
        [
            ({}, "Account: not connected"),
            ({"social_connection_username": "bob", "social_connection_platform": "x"},
             "Account: @bob (x)"),
        ],
    )
    def test_account_line(self, state, expected):
        """The planner decides thread support from the platform; "not connected"
        vs a named platform is the difference between honouring and refusing a
        thread request."""
        assert build_config_summary(state).splitlines()[0] == expected

"""Graph engine: the three deterministic finalize nodes.

These nodes are the ONLY thing the user reads after a pipeline branch runs, and
they are also where billing is decided: ``mark_noop`` on the run state is what
makes the runner report ``billable=False``. So every case here pins TWO things —
the exact message and whether ``_noop`` was set. A missing ``mark_noop`` charges
a generation for a turn that produced nothing; a spurious one hands out free
generations. Neither is visible anywhere else in the stack.
"""

import asyncio

import pytest

from app.agents.graph.finalize import create_finalize_node, edit_finalize_node
from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.pipeline.schemas import PostPlan

from tests.factories import make_connection
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

DEFAULT_CREATE_FAILURE = "Failed: something went wrong while generating your post."


def _msg(event) -> str:
    """Text of an ``Event(message=...)`` — what the user actually sees."""
    content = getattr(event, "content", None)
    if content is not None and getattr(content, "parts", None):
        return content.parts[0].text or ""
    return ""


def _run(node, summary, state=None):
    """Run a finalize node on a fresh state; return (message, state).

    No ``_reply_language`` in state → English, which makes no model call.
    """
    ctx = FakeCtx(state if state is not None else {})
    event = asyncio.run(node(ctx, summary))
    return _msg(event), ctx.state


# ---------------------------------------------------------------------------
# create_finalize_node
# ---------------------------------------------------------------------------


class TestCreateFinalizeErrors:
    """Error relays: the branch produced no post, so the turn must not bill."""

    def test_link_error_is_relayed_verbatim_and_not_billed(self):
        """Link extraction failure must surface the extractor's own wording —
        the classic rule is 'never silently web-search instead' — and a turn
        that made nothing must not consume a generation."""
        msg, state = _run(
            create_finalize_node, {"link_error": "Could not read the link."}
        )
        assert msg == "Could not read the link."
        assert state["_noop"] is True

    def test_guard_error_is_relayed_and_not_billed(self):
        """No account / no model / unparseable request all arrive as `error`."""
        msg, state = _run(
            create_finalize_node, {"error": "No AI model is available…"}
        )
        assert msg == "No AI model is available…"
        assert state["_noop"] is True

    def test_the_facts_question_follows_the_draft_and_the_draft_is_billed(self):
        """A draft first, the planner's question after it."""
        question = "Який був рахунок і хто грав?"
        msg, state = _run(create_finalize_node, {
            "created": 1, "failed": 0, "facts_question": question,
        })
        assert msg.endswith(f"\n\n{question}") and not msg.startswith(question)
        assert "_noop" not in state

    def test_link_error_wins_over_a_generic_error(self):
        """Both keys can be set when the link failed inside a guarded branch;
        the link message is the specific one, so it must win."""
        msg, _ = _run(
            create_finalize_node, {"link_error": "Paywalled", "error": "generic"}
        )
        assert msg == "Paywalled"


class TestCreateFinalizeOutcomes:
    def test_all_created_is_billed(self):
        """Full success is the only path that must charge the user."""
        msg, state = _run(create_finalize_node, {"created": 3, "failed": 0})
        assert msg == "Created!"
        assert "_noop" not in state

    @pytest.mark.parametrize("message", [
        "Generate an image for this post",
        "Write a post with a video",
        "Додай фото до поста",
    ])
    def test_finalize_uses_planner_notes_instead_of_guessing_media_from_text(self, message):
        reply, state = _run(create_finalize_node, {"created": 1, "failed": 0},
                            {"_turn_message": message})
        assert reply == "Created!"
        assert "_noop" not in state

    def test_video_topic_without_media_request_has_plain_created_reply(self):
        reply, _ = _run(create_finalize_node, {"created": 1, "failed": 0},
                        {"_turn_message": "Write about video marketing"})
        assert reply == "Created!"

    def test_partial_success_reports_the_first_failure_and_still_bills(self):
        """Real work happened — 2 posts exist — so the turn stays billable even
        though one writer failed."""
        msg, state = _run(
            create_finalize_node,
            {"created": 2, "failed": 1, "failures": ["char"]},
        )
        assert msg == "Created 2 post(s) — 1 failed: char"
        assert "_noop" not in state

    def test_partial_success_without_a_reason_falls_back(self):
        """`failures` can be empty while `failed>0` (counter-only summaries)."""
        msg, _ = _run(create_finalize_node, {"created": 2, "failed": 1, "failures": []})
        assert msg == "Created 2 post(s) — 1 failed: unknown error"

    def test_total_failure_reports_the_first_reason_and_does_not_bill(self):
        msg, state = _run(
            create_finalize_node,
            {"created": 0, "failed": 3, "failures": ["r1", "r2"]},
        )
        assert msg == "Failed: r1"
        assert state["_noop"] is True

    def test_total_failure_without_reasons_uses_the_default_wording(self):
        msg, state = _run(
            create_finalize_node, {"created": 0, "failed": 3, "failures": []}
        )
        assert msg == DEFAULT_CREATE_FAILURE
        assert state["_noop"] is True

    def test_pure_remove_via_create_confirms_instead_of_failing(self):
        """The CREATE backstop (count=0 + archive_first) archives and writes
        nothing. Reporting a generation failure there was the original bug."""
        msg, state = _run(
            create_finalize_node, {"created": 0, "failed": 0, "archived": 1}
        )
        assert msg == "Moved to archive."
        assert state["_noop"] is True

    def test_nothing_happened_is_not_reported_as_a_generation_failure(self):
        msg, _ = _run(
            create_finalize_node, {"created": 0, "failed": 0, "archived": 0}
        )
        assert not msg.startswith("Failed:")


class TestCreateFinalizeNote:
    """`note` carries the thread-refusal explanation from normalize_plan."""

    NOTE = "LinkedIn takes no threads, so each post stands alone."

    @pytest.mark.parametrize(
        "summary,expected",
        [
            ({"created": 2, "failed": 0}, "Created!"),
            ({"created": 0, "failed": 0, "archived": 1}, "Moved to archive."),
            ({"created": 0, "failed": 1, "failures": ["r"]}, "Failed: r"),
        ],
    )
    def test_note_is_appended_after_a_blank_line(self, summary, expected):
        msg, _ = _run(create_finalize_node, {**summary, "note": self.NOTE})
        assert msg == f"{expected}\n\n{self.NOTE}"

    def test_note_is_dropped_on_the_error_short_circuit(self):
        """Pinned as-is: the error branch returns before the note is appended.
        If that ever changes, the refusal note would start appearing under
        unrelated guard errors."""
        msg, _ = _run(
            create_finalize_node, {"error": "No account", "note": self.NOTE}
        )
        assert msg == "No account"


class TestCreateFinalizeCoercion:
    """The node input is whatever the previous node yielded — never trusted."""

    @pytest.mark.parametrize(
        "node_input",
        [None, "just a string", 42, [], PostPlan(brief="x")],
        ids=["none", "str", "int", "list", "pydantic"],
    )
    def test_non_dict_input_degrades_to_a_failure_instead_of_raising(
        self, node_input
    ):
        msg, state = _run(create_finalize_node, node_input)
        assert msg == DEFAULT_CREATE_FAILURE
        assert state["_noop"] is True


class TestCreateFinalizeTopicAsk:
    """No topic and an empty creator profile: the ask names the real gap.

    A user who already connected X or Threads but picked no account in this chat
    was told to "connect" one; the fact read is whether such a connection exists.
    """

    PICK = "pick your X or Threads account in the chat"
    CONNECT = "connect your X or Threads account"

    @pytest.mark.parametrize("platform", ["x", "threads"])
    def test_connected_but_not_picked_is_asked_to_pick(self, db, user, platform):
        make_connection(db, user, platform=platform)
        msg, state = _run(create_finalize_node, {"needs_topic": True}, {"_user_id": str(user.id)})
        assert msg.startswith("Happy to write — what should it be about?")
        assert self.PICK in msg
        assert self.CONNECT not in msg
        assert state["_noop"] is True

    def test_no_connection_is_asked_to_connect(self, db, user):
        msg, state = _run(create_finalize_node, {"needs_topic": True}, {"_user_id": str(user.id)})
        assert self.CONNECT in msg
        assert self.PICK not in msg
        assert state["_noop"] is True

    def test_only_a_bluesky_connection_is_asked_to_connect(self, db, user):
        # Bluesky posts make no creator profile, so picking it would not help.
        make_connection(db, user, platform="bluesky")
        msg, _ = _run(create_finalize_node, {"needs_topic": True}, {"_user_id": str(user.id)})
        assert self.CONNECT in msg

    def test_another_users_connection_does_not_count(self, db, user, second_user):
        make_connection(db, second_user, platform="x")
        msg, _ = _run(create_finalize_node, {"needs_topic": True}, {"_user_id": str(user.id)})
        assert self.CONNECT in msg

    def test_a_picked_account_gets_no_account_line_and_no_db_read(self):
        # No `db` fixture: any session opened here raises.
        msg, state = _run(
            create_finalize_node, {"needs_topic": True},
            {"_user_id": "00000000-0000-0000-0000-000000000001", "social_connection_id": "abc"},
        )
        assert msg.startswith("Happy to write — what should it be about?")
        assert "account" not in msg
        assert state["_noop"] is True

    def test_ukrainian_user_gets_the_pick_line_translated(self, db, user, monkeypatch):
        # As many lines as the English: a translation that drops one is refused.
        UK_PICK = "Про що написати?\n\nДайте тему, нотатки або посилання."
        llm = install_fake_openrouter(
            monkeypatch, FakeOpenRouterClient(lambda call: UK_PICK, repeat_last=True)
        )
        make_connection(db, user, platform="x")
        msg, state = _run(
            create_finalize_node, {"needs_topic": True},
            {"_user_id": str(user.id), "_reply_language": "Ukrainian"},
        )
        assert msg == UK_PICK
        assert len(llm.calls) == 1
        assert self.PICK in llm.calls[0].prompt
        assert state["_noop"] is True


# ---------------------------------------------------------------------------
# edit_finalize_node
# ---------------------------------------------------------------------------


class TestEditFinalize:
    def test_error_is_relayed_and_not_billed(self):
        msg, state = _run(edit_finalize_node, {"error": "Nothing to edit."})
        assert msg == "Nothing to edit."
        assert state["_noop"] is True

    def test_updates_are_billed(self):
        msg, state = _run(edit_finalize_node, {"updated": 2, "failed": 0})
        assert msg == "Updated!"
        assert "_noop" not in state

    def test_translation_creates_new_posts_and_says_created(self):
        """Translate produces new posts rather than mutating the original."""
        msg, state = _run(edit_finalize_node, {"updated": 0, "created": 1})
        assert msg == "Created!"
        assert "_noop" not in state

    def test_a_mixed_translate_and_rewrite_turn_reports_updated(self):
        """`edit_dispatch_node` runs rewrite and translate ops in ONE gather, so
        both counters can be non-zero on the same turn. The `created` branch is
        guarded by `not updated` for exactly this — dropping that guard would
        tell a user who rewrote two posts and translated one that nothing was
        updated."""
        msg, state = _run(edit_finalize_node, {"updated": 2, "created": 1, "failed": 0})
        assert msg == "Updated!"
        assert "_noop" not in state

    def test_total_failure_is_not_billed(self):
        msg, state = _run(
            edit_finalize_node,
            {"updated": 0, "created": 0, "failed": 2, "failures": ["r"]},
        )
        assert msg == "Failed: r"
        assert state["_noop"] is True

    def test_total_failure_without_reasons_uses_the_edit_default(self):
        msg, state = _run(
            edit_finalize_node, {"updated": 0, "created": 0, "failed": 2}
        )
        assert msg == "Failed: something went wrong."
        assert state["_noop"] is True

    def test_partial_update_still_bills(self):
        """One post really was rewritten — the user got value, so charge."""
        msg, state = _run(
            edit_finalize_node, {"updated": 1, "failed": 1, "failures": ["r"]}
        )
        assert msg == "Updated — but 1 post(s) failed: r"
        assert "_noop" not in state

    def test_partial_update_without_reasons_falls_back(self):
        msg, _ = _run(edit_finalize_node, {"updated": 1, "failed": 1, "failures": []})
        assert msg == "Updated — but 1 post(s) failed: unknown error"

    def test_thread_summary_shape_has_no_created_key(self):
        """thread_apply_node reuses this node but never emits `created`; a
        `summary["created"]` lookup here would KeyError on every thread edit."""
        msg, state = _run(
            edit_finalize_node, {"updated": 1, "failed": 0, "failures": []}
        )
        assert msg == "Updated!"
        assert "_noop" not in state

    @pytest.mark.parametrize("node_input", [None, "str", PostPlan(brief="x")])
    def test_non_dict_input_degrades_to_updated(self, node_input):
        """Pinned: an empty summary has no failures, so the edit branch says
        'Updated!' and BILLS. Different polarity from create_finalize — worth
        seeing explicitly if the coercion is ever changed."""
        msg, state = _run(edit_finalize_node, node_input)
        assert msg == "Updated!"
        assert "_noop" not in state

    # A writer that hands the post back unchanged.

    def test_an_unchanged_edit_within_the_named_limit_says_it_fits_and_is_not_billed(self):
        msg, state = _run(edit_finalize_node, {
            "updated": 0, "created": 0, "failed": 0, "failures": [],
            "unchanged": 1, "unchanged_positions": [1], "unchanged_fits": True,
        })
        assert msg == "That post already fits that limit — nothing changed."
        assert state["_noop"] is True

    def test_an_unchanged_edit_says_nothing_changed_and_is_not_billed(self):
        msg, state = _run(edit_finalize_node, {
            "updated": 0, "created": 0, "failed": 0, "failures": [],
            "unchanged": 1, "unchanged_positions": [2], "unchanged_fits": False,
        })
        assert msg == ("Post 2 already does what you asked, so I left it as it was. Tell me what you'd like "
                       "different — a new hook, another angle, a shorter take — and I'll change it.")
        assert state["_noop"] is True

    def test_a_mixed_turn_names_the_unchanged_post_and_bills(self):
        msg, state = _run(edit_finalize_node, {
            "updated": 1, "created": 0, "failed": 0, "failures": [],
            "unchanged": 1, "unchanged_positions": [2], "unchanged_fits": False,
        })
        assert msg == "Updated!\n\nPost 2 stayed the same — it already does what you asked."
        assert "_noop" not in state

    def test_a_mixed_turn_with_posts_that_fit_names_them(self):
        msg, _ = _run(edit_finalize_node, {
            "updated": 1, "created": 0, "failed": 0, "failures": [],
            "unchanged": 2, "unchanged_positions": [2, 3], "unchanged_fits": True,
        })
        assert msg == "Updated!\n\nPosts 2 and 3 stayed the same — they already fit that limit."


# ---------------------------------------------------------------------------
# manage_finalize_node
# ---------------------------------------------------------------------------


class TestManageFinalizeHistory:
    def test_error_is_relayed_and_not_billed(self):
        msg, state = _run(manage_finalize_node, {"error": "Nothing to manage."})
        assert msg == "Nothing to manage."
        assert state["_noop"] is True

    def test_empty_history_is_not_billed(self):
        """A read-only listing runs no model, so it must not spend a generation.
        (manage_apply marks the noop; finalize only renders.)"""
        msg, state = _run(manage_finalize_node, {"history": []})
        assert msg == "No archived posts yet."

    def test_history_is_numbered_flattened_and_truncated(self):
        msg, state = _run(
            manage_finalize_node,
            {
                "history": [
                    {"post": "  first\nsecond  "},
                    {"post": "x" * 200},
                    {"post": None},
                ]
            },
        )
        lines = msg.split("\n")
        assert lines[0] == "Archived posts:"
        assert lines[1] == "1. first second"
        assert lines[2] == "2. " + "x" * 120 + "…"
        assert lines[3] == "3. "

    @pytest.mark.parametrize(
        "body,line",
        [
            ("- tip one", "1. \\- tip one"),
            ("* tip", "1. \\* tip"),
            ("+ tip", "1. \\+ tip"),
            ("1. step one", "1. 1\\. step one"),
            ("12) step", "1. 12\\) step"),
            ("2024. A year", "1. 2024\\. A year"),
            ("# Title", "1. \\# Title"),
            ("> quoted", "1. \\> quoted"),
            ("---", "1. \\---"),
            ("-", "1. \\-"),
            # No block marker: verbatim, inline markdown and all.
            ("-5% off *today*", "1. -5% off *today*"),
            ("3.5% growth", "1. 3.5% growth"),
            ("#hashtag first", "1. #hashtag first"),
        ],
    )
    def test_a_leading_block_marker_is_escaped(self, body, line):
        """A body opening with "- " rendered a stray bullet inside the numbered
        listing; its marker is escaped, the rest of the body kept verbatim."""
        msg, _ = _run(manage_finalize_node, {"history": [{"post": body}]})
        assert msg.split("\n")[1] == line

    def test_history_is_appended_to_the_action_it_accompanied(self):
        """A mixed manage turn confirms the action AND shows the listing."""
        msg, _ = _run(
            manage_finalize_node,
            {"done": 1, "failed": 0, "kind": "save_to_drafts", "history": [{"post": "old"}]},
        )
        assert msg.startswith("Saved to drafts!")
        assert "Archived posts:" in msg and "1. old" in msg


class TestManageFinalizeActions:
    @pytest.mark.parametrize(
        "kind,expected",
        [
            ("save_to_drafts", "Saved to drafts!"),
            ("restore_last", "Restored!"),
            ("", "Done!"),
        ],
    )
    def test_action_wording_per_kind(self, kind, expected):
        """`kind` is the FIRST planned op's action; an unmapped kind must still
        confirm rather than leak the raw action name. A manage
        turn writes no post, so none of them is a generation."""
        msg, state = _run(manage_finalize_node, {"done": 1, "failed": 0, "kind": kind})
        assert msg == expected
        assert state["_noop"] is True

    def test_partial_manage_confirms_and_is_not_billed(self):
        msg, state = _run(
            manage_finalize_node, {"done": 1, "failed": 1, "kind": "save_to_drafts"}
        )
        assert msg == "Saved to drafts! (1 failed)"
        assert state["_noop"] is True

    def test_a_listing_with_an_action_is_not_billed(self):
        _, state = _run(
            manage_finalize_node,
            {"done": 1, "failed": 0, "kind": "remove_archived", "history": [{"post": "a"}]},
        )
        assert state["_noop"] is True

    def test_total_manage_failure_is_not_billed(self):
        msg, state = _run(
            manage_finalize_node, {"done": 0, "failed": 1, "failures": ["r"]}
        )
        assert msg == "Failed: r"
        assert state["_noop"] is True

    def test_total_manage_failure_without_reasons(self):
        msg, state = _run(manage_finalize_node, {"done": 0, "failed": 1})
        assert msg == "Failed: something went wrong."
        assert state["_noop"] is True

    @pytest.mark.parametrize("node_input", [None, "str", PostPlan(brief="x")])
    def test_non_dict_input_degrades_to_done(self, node_input):
        msg, state = _run(manage_finalize_node, node_input)
        assert msg == "Done!"
        assert state["_noop"] is True


class TestManageFinalizeArchiveReplies:
    """Previews end on a word, the "which archived post?" reply is built
    from the real count, and a reply about the archive marks the next turn."""

    def test_long_preview_is_cut_at_a_word_with_an_ellipsis(self):
        body = "word " * 40  # 200 chars
        msg, _ = _run(manage_finalize_node, {"history": [{"post": body}]})
        line = msg.split("\n")[1]
        assert line.endswith("word…")
        assert len(line) <= len("1. ") + 121

    def test_short_preview_is_whole(self):
        msg, _ = _run(manage_finalize_node, {"history": [{"post": "Short one."}]})
        assert msg.split("\n")[1] == "1. Short one."

    def test_listing_marks_the_next_turn(self):
        _, state = _run(manage_finalize_node, {"history": [{"post": "a"}]})
        assert state["_reply_about_archive"] is True
        _, state = _run(manage_finalize_node, {"done": 1, "failed": 0, "kind": "archive"})
        assert "_reply_about_archive" not in state

    def test_not_found_names_the_count_and_a_real_number(self):
        msg, state = _run(
            manage_finalize_node,
            {"done": 0, "failed": 1, "failures": ["The referenced post does not exist."],
             "archived_not_found": {"total": 4, "listed": 4}},
        )
        assert msg == (
            "That post isn't in your archive — you have 4 archived posts. "
            'Tell me its number in the archived list (1–4), e.g. "delete number 4".'
        )
        assert "referenced" not in msg
        assert state["_noop"] is True
        assert state["_reply_about_archive"] is True

    def test_not_found_with_the_listing_attached(self):
        msg, _ = _run(
            manage_finalize_node,
            {"done": 0, "failed": 1, "history": [{"post": "a"}],
             "archived_not_found": {"total": 1, "listed": 1}},
        )
        assert msg.startswith("That post isn't in your archive — you have 1 archived post. ")
        assert "(1)" in msg
        assert msg.endswith("Archived posts:\n1. a")

    def test_not_found_with_an_empty_archive(self):
        msg, _ = _run(
            manage_finalize_node,
            {"done": 0, "failed": 1, "archived_not_found": {"total": 0, "listed": 0}},
        )
        assert msg == "You have no archived posts — there's nothing there to delete."

    def test_empty_archive_with_the_listing_says_it_once(self):
        msg, state = _run(
            manage_finalize_node,
            {"done": 0, "failed": 1, "history": [],
             "archived_not_found": {"total": 0, "listed": 0}},
        )
        assert msg == "No archived posts yet."
        assert state["_noop"] is True


class TestManageFinalizeRound3:
    """Board not-found from code, archive context after a permanent delete."""

    def test_board_not_found_is_the_board_count(self):
        msg, state = _run(
            manage_finalize_node,
            {"done": 0, "failed": 1, "board_not_found": {"total": 1}},
        )
        assert msg == (
            "There's no post with that number — you have 1 post in this chat. "
            'Tell me its number (1), e.g. "delete number 1".'
        )
        assert state["_noop"] is True
        assert "_reply_about_archive" not in state

    @pytest.mark.parametrize("kind", ["restore_last", "save_to_drafts"])
    def test_other_actions_do_not(self, kind):
        _, state = _run(manage_finalize_node, {"done": 1, "failed": 0, "kind": kind})
        assert "_reply_about_archive" not in state

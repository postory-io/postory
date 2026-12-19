"""The state contract of `post_core`.

`post_core` never touches the DB: it writes plain string keys onto a session-state
mapping (`_pending_post:<uuid>`, `_pending_update:<id>`, `_shadow_posts_to_cleanup`,
`_thread_shadow_sync`, `_selection_replace_pending`) that `agent_runner.run_agent` reads
*after* the run to merge posts, delete shadow DB rows and re-home thread segments.
Nothing type-checks those names and nothing raises when one drifts — posts silently stop
merging and shadow rows silently leak. Complements `test_post_tools_pure.py` (happy
paths); the cases here are the boundaries, the rejections and the "must NOT have happened".
`post_core_manage` is in `test_post_core_drafts.py` — split for the 500-line cap.
"""

import asyncio
import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.services.post_formats import resolve_format
from app.agents.tools import post_core
from app.agents.tools.post_core import (
    POST_GONE, apply_thread_edit_core, archive_all_posts_core, archive_post_core, check_char_violation,
    current_parts, format_char_rejection, get_post_by_id, persist_new_post, persist_post_update,
    resolve_char_limit, thread_add_part_core, thread_edit_part_core, thread_part_limit,
    thread_remove_part_core, thread_reorder_parts_core,
)
from tests.support.time import NOW, freeze

FROZEN_ISO = NOW.isoformat()


def st(**kw) -> dict:
    """Canonical session state. `_session_id=None` skips the Redis in-progress store."""
    return {"_session_id": None, "posts": [], "archived_posts": [], "selected_post_id": None, **kw}


def thread_st(parts=("part1", "part2"), *, platform="x", **kw) -> dict:
    state = st(social_connection_platform=platform, **kw)
    state["posts"] = [{"id": "t1", "post": parts[0], "parts": list(parts),
                       "is_thread": len(parts) > 1, "model": "sonnet"}]
    return state


@pytest.fixture()
def spy_in_progress(monkeypatch):
    """Record in-progress-store calls instead of hitting Redis. `post_core` imports
    these by name, so the patch target is `post_core.<name>`."""
    calls = SimpleNamespace(posts=[], updates=[], archived=[])
    monkeypatch.setattr(post_core, "add_in_progress_post", lambda s, p: calls.posts.append((s, p)))
    monkeypatch.setattr(post_core, "add_in_progress_update", lambda s, u: calls.updates.append((s, u)))
    monkeypatch.setattr(post_core, "add_in_progress_archived_ids", lambda s, i: calls.archived.append((s, i)))
    return calls


class TestCharLimits:
    @pytest.mark.parametrize("source,limit", [
        ({}, None), ({"char_limit": 700}, None),
        ({"char_limit": 200}, None), ({}, 600), ({}, 200),
    ])
    def test_threads_hard_cap_applies_after_preference_precedence(self, source, limit):
        value, _ = resolve_char_limit(st(social_connection_platform="threads", **source), limit)
        assert value == (200 if source.get("char_limit") == 200 or limit == 200 else 500)

    def test_non_threads_keep_existing_precedence(self):
        assert resolve_char_limit(st(social_connection_platform="x", char_limit=700,
                                     _social_connection_data={"verified_type": "blue"}), 600)[0] == 600

    def test_config_limit_alone_is_returned_with_its_description(self):
        """The description string is what the writer prompt shows the model."""
        assert resolve_char_limit(st(char_limit=300)) == (300, "config limit (300 chars)")

    def test_the_lower_of_the_config_limit_and_the_format_wins(self):
        """U2: the caller passes the card that holds the text; the chat's format alone caps nothing."""
        card = resolve_format("one_liner")
        assert resolve_char_limit(st(char_limit=100), card=card) == (100, "config limit (100 chars)")
        assert resolve_char_limit(st(char_limit=500), card=card) == (150, "post format 'One-Liner' limit (150 chars)")
        assert resolve_char_limit(st(), 300, card=card)[0] == 150  # a stored limit of a recreated post
        assert resolve_char_limit(st(), 120, card=card)[0] == 120
        assert resolve_char_limit(st(post_type=card.option())) == (None, None)

    def test_string_char_limit_from_json_state_is_coerced(self):
        """State round-trips through JSON, so numbers arrive as strings."""
        assert resolve_char_limit(st(char_limit="300")) == (300, "config limit (300 chars)")

    def test_zero_char_limit_is_a_real_limit_not_unset(self):
        """`is not None` here means 0 is a 0-char cap, while
        `state_helpers._get_char_limit_display` uses `if limit:` and calls 0 unset.
        Pinned so the divergence stays deliberate rather than accidental."""
        assert resolve_char_limit(st(char_limit=0)) == (0, "config limit (0 chars)")

    def test_rejection_message_floors_the_target_at_one_char(self):
        """`max(limit - 20, 1)` — a small limit must not tell the model to aim for -10."""
        assert "Aim for under 1 to be safe" in format_char_rejection(30, 20, 10, "X", 1)

    def test_length_is_counted_in_code_points_not_graphemes(self):
        """A ZWJ family is 1 grapheme / 5 code points. The FE counter must match."""
        family = "\U0001f468‍\U0001f469‍\U0001f467"
        assert len(family) == 5
        assert check_char_violation(family, 5) is None
        assert check_char_violation(family, 4) == {"length": 5, "over_by": 1}

    def test_length_is_counted_the_way_the_target_platform_counts(self):
        """X weighs an emoji 2 and any link 23; Bluesky counts graphemes; Studio agrees with publish."""
        emoji_post = "a" * 140 + "\U0001f525" * 70  # len 210, X weight 280
        assert check_char_violation(emoji_post, 280, "x") is None
        assert check_char_violation(emoji_post + "!", 280, "twitter") == {"length": 281, "over_by": 1}
        cjk = "字" * 141  # len 141, X weight 282
        assert check_char_violation(cjk, 280) is None
        assert check_char_violation(cjk, 280, "x") == {"length": 282, "over_by": 2}
        link = "see https://example.com/" + "p" * 300  # one link: 4 + 23
        assert check_char_violation(link, 280, "x") is None
        assert check_char_violation(link, 280, "threads") is not None
        family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
        assert check_char_violation(family * 300, 300, "bluesky") is None
        assert "X weighted count" in format_char_rejection(282, 2, 280, "X", 1, "x")


class TestPersistence:
    def test_duplicate_ids_resolve_to_the_first_match(self):
        """Snapshots reuse ids across lists; first-wins is the relied-on behaviour."""
        posts = [{"id": "p1", "post": "first"}, {"id": "p1", "post": "second"}]
        assert get_post_by_id(posts, "p1")["post"] == "first"

    def test_new_post_payload_shape_is_exactly_what_the_runner_merges(self):
        """The runner reads these eight keys by name; a renamed one breaks it."""
        state = st()
        with freeze():
            post = persist_new_post(state, "hello", None, "sonnet")
        assert set(post) == {"id", "post", "parts", "is_thread", "created_at",
                             "updated_at", "archived_at", "model"}
        assert post["parts"] is None and post["is_thread"] is False
        assert post["archived_at"] is None
        assert post["created_at"] == post["updated_at"] == FROZEN_ISO
        assert FROZEN_ISO.endswith("+00:00")

    def test_a_one_account_chat_pins_its_account_on_the_new_post(self):
        """A later "Write for" change moves only new posts; a translation
        copy keeps its source's account; a chat of several accounts pins none."""
        one = st(social_connection_id="bsky", social_connection_ids=["bsky"],
                 posts=[{"id": "src", "post": "hi", "social_connection_id": "threads"}])
        assert persist_new_post(one, "a", None, None)["social_connection_id"] == "bsky"
        copy = persist_new_post(one, "b", None, None, translated_from="src", translation_language="uk")
        assert copy["social_connection_id"] == "threads"
        several = st(social_connection_id="x", social_connection_ids=["x", "bsky"])
        assert "social_connection_id" not in persist_new_post(several, "c", None, None)
        assert "social_connection_id" not in persist_new_post(st(), "d", None, None)

    def test_parallel_creators_get_distinct_pending_keys(self):
        """The uuid in the key is the only thing stopping two creators colliding."""
        state = st()
        persist_new_post(state, "one", None, "sonnet")
        persist_new_post(state, "two", None, "opus")
        assert len([k for k in state if k.startswith("_pending_post:")]) == 2
        assert state["_pending_post_count"] == 2
        assert state["posts"] == []  # never written directly — the runner merges

    async def test_fan_out_never_collapses_two_posts_onto_one_key(self):
        """§4 concurrency. `dispatch` fans creators out with `asyncio.gather` over one
        shared state — 8 writers must leave 8 pending keys and a count of 8."""
        state = st()

        async def create(i):
            return persist_new_post(state, f"p{i}", None, None)

        await asyncio.gather(*[create(i) for i in range(8)])
        assert len([k for k in state if k.startswith("_pending_post:")]) == 8
        assert state["_pending_post_count"] == 8

    def test_no_session_id_skips_the_in_progress_store(self, spy_in_progress):
        """Sync in-request callers pass no session id and must not hit Redis."""
        persist_new_post(st(), "hello", None, None)
        assert spy_in_progress.posts == []

    def test_session_id_mirrors_the_same_dict_into_the_in_progress_store(self, spy_in_progress):
        """The FE polls that store mid-run; a divergent copy shows stale text."""
        post = persist_new_post(st(_session_id="s1"), "hello", None, None)
        assert spy_in_progress.posts == [("s1", post)]

    def test_update_without_existing_parts_omits_the_parts_key(self):
        """The runner branches on `"parts" in update_data`, not truthiness — a
        `parts: None` key would wrongly flatten a thread into a single post."""
        state = st()
        update = persist_post_update(state, "p1", "new text")
        assert "parts" not in update
        assert state["_pending_update:p1"] is update
        assert state["_has_pending_update"] is True

    def test_empty_existing_parts_yields_a_single_part_list(self):
        """`[]` is not `None`: the key IS written, so the runner recomputes
        is_thread from a 1-element list and correctly gets False."""
        assert persist_post_update(st(), "p1", "only", [])["parts"] == ["only"]


class TestArchiving:
    def test_unknown_id_leaves_every_list_untouched(self):
        """A miss must be completely inert, not a partial mutation."""
        state = st(posts=[{"id": "p1", "post": "keep"}], selected_post_id="p1")
        before = ([dict(p) for p in state["posts"]], list(state["archived_posts"]), state["selected_post_id"])
        assert archive_post_core(state, "nope")["success"] is False
        assert ([dict(p) for p in state["posts"]], state["archived_posts"],
                state["selected_post_id"]) == before

    def test_soft_archive_does_not_schedule_shadow_cleanup(self):
        """Undo keeps the archived post's existing media-backed shadow."""
        state = st(posts=[{"id": "p1", "post": "x", "db_post_id": "D1"}], _shadow_posts_to_cleanup=["D0"])
        archive_post_core(state, "p1")
        assert state["_shadow_posts_to_cleanup"] == ["D0"]
        assert state["archived_posts"][0]["db_post_id"] == "D1"

    def test_post_without_shadow_row_creates_no_cleanup_key(self):
        """A `None` in that list would make the runner delete-by-None."""
        state = st(posts=[{"id": "p1", "post": "x"}])
        archive_post_core(state, "p1")
        assert "_shadow_posts_to_cleanup" not in state

    def test_archiving_a_sibling_never_disturbs_the_selection(self):
        """`_selection_replace_pending` promotes a new post into the selected slot —
        setting it here would silently steal the user's selection."""
        state = st(posts=[{"id": "A", "post": "a"}, {"id": "B", "post": "b"}], selected_post_id="A")
        archive_post_core(state, "B")
        assert state["selected_post_id"] == "A"
        assert "_selection_replace_pending" not in state
        assert [p["id"] for p in state["posts"]] == ["A"]  # untargeted post untouched

    def test_archived_at_is_tz_aware_iso(self):
        """`sessions.py` parses this back with `fromisoformat`."""
        state = st(posts=[{"id": "p1", "post": "x"}])
        with freeze():
            archive_post_core(state, "p1")
        stamped = state["archived_posts"][0]["archived_at"]
        assert datetime.fromisoformat(stamped).utcoffset().total_seconds() == 0
        assert stamped == FROZEN_ISO

    def test_archive_all_on_an_empty_session_is_a_no_op(self, spy_in_progress):
        """`SADD` with zero members raises — the empty guard must hold."""
        state = st(_session_id="s1")
        assert archive_all_posts_core(state)["archived_count"] == 0
        assert "_selection_replace_pending" not in state
        assert spy_in_progress.archived == []

    def test_archive_all_without_a_selection_sets_no_replace_flag(self):
        """The flag means "promote a replacement"; with nothing selected the runner
        would hijack the selection on the next created post."""
        state = st(posts=[{"id": c, "post": c} for c in "abc"])
        archive_all_posts_core(state)
        assert state["selected_post_id"] is None
        assert "_selection_replace_pending" not in state

    def test_archive_all_with_a_selection_requests_a_replacement(self):
        """U22's twin, and the only guard on the positive branch: "rewrite all my posts"
        archives everything and the runner promotes a freshly created post into the empty
        selected slot *only* when this flag is set. Without it the user ends the turn with
        new posts and no selection, and the FE preview stays empty."""
        state = st(posts=[{"id": "a", "post": "a"}], selected_post_id="a")
        archive_all_posts_core(state)
        assert state["selected_post_id"] is None
        assert state["_selection_replace_pending"] is True

    def test_archive_all_preserves_the_shadowed_posts(self):
        """Recreate can still restore every archived media attachment."""
        state = st(posts=[{"id": "a", "post": "a", "db_post_id": "D1"}, {"id": "b", "post": "b"},
                          {"id": "c", "post": "c", "db_post_id": "D2"}],
                   _shadow_posts_to_cleanup=["D0"])
        archive_all_posts_core(state)
        assert state["_shadow_posts_to_cleanup"] == ["D0"]
        assert [p.get("db_post_id") for p in state["archived_posts"]] == ["D1", None, "D2"]

    def test_archive_all_appends_to_pre_existing_history(self):
        """Overwriting `archived_posts` would destroy the user's undo history."""
        state = st(posts=[{"id": "new", "post": "n"}], archived_posts=[{"id": "old", "post": "o"}])
        archive_all_posts_core(state)
        assert [p["id"] for p in state["archived_posts"]] == ["old", "new"]


class TestThreadPrimitives:
    @pytest.mark.parametrize("platform,expected", [
        ("x", 280), ("threads", 500), ("bluesky", 300),
        ("linkedin", None), ("", None), (None, None),
    ])
    def test_per_part_limit_by_platform(self, platform, expected):
        """Only X, Threads and Bluesky support per-part thread limits;
        LinkedIn and an absent platform have no configured per-part limit."""
        assert thread_part_limit(st(social_connection_platform=platform)) == expected

    @pytest.mark.parametrize("parts,expected", [
        (None, ["body"]), ([], ["body"]), (["a", "b"], ["a", "b"]),
    ])
    def test_current_parts_treats_a_single_post_as_one_part(self, parts, expected):
        """`[]` must not yield an empty edit that then fails the non-empty guard."""
        assert current_parts({"post": "body", "parts": parts}) == expected


class TestApplyThreadEdit:
    def test_rejected_over_limit_edit_leaves_no_orphan_snapshot(self):
        """The snapshot IS the user's undo — a rejected edit that still wrote one
        would fill the history with phantom copies of the unchanged post."""
        state = thread_st()
        result = apply_thread_edit_core(state, "t1", ["part1", "x" * 300], "edit", validate_texts=["x" * 300])
        assert result["success"] is False
        assert state["archived_posts"] == []
        assert state["posts"][0]["parts"] == ["part1", "part2"]

    def test_unknown_post_id_writes_nothing(self):
        """Lookup happens after validation — the snapshot must still not land."""
        state = thread_st()
        result = apply_thread_edit_core(state, "ghost", ["a", "b"], "edit", validate_texts=[])
        assert result["success"] is False and result["error"] == POST_GONE
        assert state["archived_posts"] == []
        assert "_thread_shadow_sync" not in state

    def test_validate_texts_none_checks_the_whole_list(self):
        """Legacy callers pass None and get whole-list validation, so a pre-existing
        over-limit part blocks the edit."""
        state = thread_st()
        assert apply_thread_edit_core(state, "t1", ["x" * 300, "part2"], "edit")["success"] is False

    def test_no_platform_means_no_per_part_limit(self):
        """Sessions without a connection must not silently inherit X's 280."""
        state = thread_st(platform=None)
        assert apply_thread_edit_core(state, "t1", ["y" * 5000, "part2"], "edit")["success"] is True

    def test_snapshot_captures_the_prior_thread_under_a_fresh_id(self):
        """`original_post_id` is how the FE offers "restore"; a shared id would make
        the snapshot collide with the live post."""
        state = thread_st()
        with freeze():
            apply_thread_edit_core(state, "t1", ["new1", "new2", "new3"], "edit", validate_texts=["new3"])
        snap = state["archived_posts"][0]
        assert snap["id"] != "t1" and uuid.UUID(snap["id"])
        assert snap["original_post_id"] == "t1"
        assert snap["parts"] == ["part1", "part2"]
        assert snap["archived_at"] == FROZEN_ISO
        assert snap["model"] == "sonnet"

    def test_repeated_edits_register_the_shadow_sync_once(self):
        """The list is carried in the persisted session state and grows once per
        edit without this guard, so a long editing session bloats every subsequent
        state write. (`agent_runner:425` re-dedupes before syncing, so the segments are
        not written twice — this guard is purely what keeps the stored list bounded.)"""
        state = thread_st()
        state["posts"][0]["db_post_id"] = "D1"
        apply_thread_edit_core(state, "t1", ["a", "b"], "edit", validate_texts=["a", "b"])
        apply_thread_edit_core(state, "t1", ["a", "c"], "edit", validate_texts=["c"])
        assert state["_thread_shadow_sync"] == ["t1"]

    def test_post_without_shadow_row_registers_no_sync(self):
        """A sync entry for a post with no DB row is a guaranteed runner miss."""
        state = thread_st()
        apply_thread_edit_core(state, "t1", ["a", "b"], "edit", validate_texts=["a", "b"])
        assert "_thread_shadow_sync" not in state

    def test_collapsing_to_one_part_clears_the_thread_shape_everywhere(self, spy_in_progress):
        """`parts` must become None (not `[text]`) or the publisher keeps treating a
        single post as a thread — including in the live FE overlay."""
        state = thread_st(_session_id="s1")
        assert apply_thread_edit_core(state, "t1", ["only"], "edit", validate_texts=["only"])["success"] is True
        post = state["posts"][0]
        assert post["parts"] is None and post["is_thread"] is False and post["post"] == "only"
        assert spy_in_progress.updates[-1][1]["parts"] is None

    def test_trailing_whitespace_is_stripped_before_the_limit_check(self):
        """280 chars + spaces is a valid X post; storing the spaces is not."""
        state = thread_st()
        text = "z" * 280 + "   "
        assert apply_thread_edit_core(state, "t1", ["part1", text], "edit", validate_texts=[text])["success"] is True
        assert state["posts"][0]["parts"][1] == "z" * 280


class TestThreadPartOps:
    def test_out_of_range_position_appends(self):
        """The LLM invents positions; an out-of-range one must not raise."""
        state = thread_st()
        thread_add_part_core(state, "t1", "new", position=99)
        assert state["posts"][0]["parts"] == ["part1", "part2", "new"]

    def test_negative_position_appends(self):
        """`-1` is truthy so it enters the branch, then fails the range test —
        Python's negative indexing must not sneak an insert before the last part."""
        state = thread_st()
        thread_add_part_core(state, "t1", "new", position=-1)
        assert state["posts"][0]["parts"] == ["part1", "part2", "new"]

    def test_position_boundary_inserts_before_and_at_the_end(self):
        """`len` inserts before the last part, `len + 1` lands at the end."""
        mid = thread_st()
        thread_add_part_core(mid, "t1", "new", position=2)
        assert mid["posts"][0]["parts"] == ["part1", "new", "part2"]
        end = thread_st()
        thread_add_part_core(end, "t1", "new", position=3)
        assert end["posts"][0]["parts"] == ["part1", "part2", "new"]

    def test_add_part_on_a_missing_post_returns_a_dict(self):
        """Tools must always return `{"success": ...}` — the graph relays it."""
        assert thread_add_part_core(thread_st(), "ghost", "new")["success"] is False

    @pytest.mark.parametrize("index", [0, 3])
    def test_remove_part_rejects_out_of_range_one_based_indices(self, index):
        """Indices are 1-based; `0` would silently pop the last part."""
        state = thread_st()
        result = thread_remove_part_core(state, "t1", index)
        assert result["success"] is False and "out of range (1..2)" in result["error"]
        assert state["posts"][0]["parts"] == ["part1", "part2"]

    def test_negative_indices_are_rejected_not_python_indexed(self):
        """§4 "LLM-supplied arguments". `-1` is a perfectly valid Python index meaning
        "the last part", so a missing lower bound turns a hallucinated index into a silent
        edit/removal of the wrong part — a data change the user never asked for."""
        state = thread_st()
        assert thread_remove_part_core(state, "t1", -1)["success"] is False
        assert thread_edit_part_core(state, "t1", -1, "new")["success"] is False
        assert state["posts"][0]["parts"] == ["part1", "part2"]

    def test_edit_part_out_of_range_leaves_the_parts_alone(self):
        """A silent no-op edit would look successful to the model."""
        state = thread_st()
        assert thread_edit_part_core(state, "t1", 5, "new")["success"] is False
        assert state["posts"][0]["parts"] == ["part1", "part2"]

    def test_text_exactly_at_the_platform_limit_is_accepted(self):
        """The limit is inclusive — an off-by-one here rejects valid posts."""
        state = thread_st()
        assert thread_edit_part_core(state, "t1", 2, "q" * 280)["success"] is True
        assert state["posts"][0]["parts"][1] == "q" * 280

    def test_reorder_rejects_a_duplicated_index(self):
        """`[1,1,2]` would drop part 3 and duplicate part 1 — data loss."""
        state = thread_st(parts=("a", "b", "c"))
        result = thread_reorder_parts_core(state, "t1", [1, 1, 2])
        assert result["success"] is False and "permutation" in result["error"]
        assert state["posts"][0]["parts"] == ["a", "b", "c"]

    def test_reorder_rejects_an_empty_order(self):
        """`[]` must be a rejection dict, never an IndexError out of the tool."""
        assert thread_reorder_parts_core(thread_st(), "t1", [])["success"] is False

"""Pins the behaviours added for reported failure patterns in chat turns.

Each class here corresponds to one failure pattern. These are the invariants;
the wording they produce is prose and is deliberately not asserted.
"""

from __future__ import annotations

import re

import pytest

from app.agents.graph.pipeline.account_check import (
    ACCOUNT_PLATFORM_KEY,
    build_account_check_reply,
)
from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY
from app.agents.graph.pipeline.angles import is_near_duplicate, opener
from app.agents.graph.pipeline.turn_notes import turn_notes as _turn_notes
from app.agents.graph.pipeline.edits import _scope_to_selection
from app.agents.graph.pipeline.planner import DEFAULT_MAX_CHARS, MAX_COUNT, normalize_plan
from app.agents.graph.pipeline.schemas import EditOperation, NormalizedPlan, PostPlan
from app.agents.shared.creator_profile import (
    build_creator_profile,
    looks_like_bare_handle,
)
from app.agents.tools.post_core import resolve_char_limit
from app.agents.tools.post_core_manage import restore_last_archived_core
from app.edition_text import account_checker

pytestmark = pytest.mark.unit


class TestParallelOptionsDiverge:
    """Sessions got one idea in three slots: the writers — which cannot see
    each other — landed on the same attractor. Each now gets its own idea
    (test_writer_ideas); the guard catches a reprint."""

    def test_a_reprinted_option_is_caught(self):
        a = "Ready is a feeling. Shipped is a fact. Only one of those teaches you anything."
        b = "Ready is a feeling. Shipped is a fact. Only one of them teaches you anything."
        assert is_near_duplicate(a, b)

    def test_a_genuinely_different_option_is_not(self):
        a = "Ready is a feeling. Shipped is a fact."
        b = "Every hour spent polishing is an hour the market spends ignoring you."
        assert not is_near_duplicate(a, b)

    def test_an_empty_candidate_never_counts_as_a_duplicate(self):
        assert not is_near_duplicate("", "anything at all")
        assert opener("") == ""


def _names_checker(reply: str) -> bool:
    """The account-check reply links the edition's account checker (the cloud: another product, since the split
    2026-11-14); an edition with none names nothing in its place."""
    checker = account_checker()
    if checker is None:
        return "unmutely" not in reply.lower() and "](http" not in reply
    return f"]({checker[1]})" in reply


def _in_app_links(reply: str) -> set[str]:
    """The in-app paths the reply links: Analytics is the only one it may offer."""
    return set(re.findall(r"\]\((/[^)\s]*)\)", reply))


class TestAccountChecksAreNotPosts:
    """Users pasted bare handles expecting a scan. They got three posts
    ABOUT the handle — one batch mocked the user's own username."""

    # Which messages ask for an account check is the router's call (ACCOUNT_CHECK);
    # the shape only names the handle the reply checks (account_check).
    @pytest.mark.parametrize("message", [
        "@oceanvibes",
        "jane_roe_photo",
        "@janeroe5588@threads.net",
    ])
    def test_a_bare_handle_shape_is_recognised(self, message):
        assert looks_like_bare_handle(message)

    @pytest.mark.parametrize("message", [
        "Create", "Recreate", "followers", "photography", "web3",
        "check my account", "@someone write a post about me",
    ])
    def test_a_word_or_a_sentence_is_not_a_handle(self, message):
        assert not looks_like_bare_handle(message)

    def test_the_reply_sends_account_checks_to_the_editions_checker(self):
        # Account checks are the edition's checker's; what Postory offers in
        # their place is Analytics.
        reply = build_account_check_reply(
            {"social_connection_platform": "threads", "social_connection_username": "me"}
        )
        assert _names_checker(reply)
        assert "](/analytics)" in reply
        assert _in_app_links(reply) <= {"/analytics"}
        assert "@me" in reply

    def test_named_linkedin_overrides_selected_x_and_does_not_offer_x_checks(self):
        reply = build_account_check_reply({
            "_turn_message": "Check my LinkedIn account",
            ACCOUNT_PLATFORM_KEY: "linkedin",
            "social_connection_platform": "x",
        })
        assert "LinkedIn" in reply and "](/analytics)" not in reply
        assert "paused" not in reply
        assert _in_app_links(reply) <= {"/analytics"}

    @pytest.mark.parametrize("named,connected", [("x", "x"), ("x", "twitter")])
    def test_x_twitter_alias_preserves_selected_handle(self, named, connected):
        reply = build_account_check_reply({
            ACCOUNT_PLATFORM_KEY: named, "social_connection_platform": connected,
            "social_connection_username": "synthetic_handle",
        })
        assert "@synthetic_handle" in reply

    def test_no_named_platform_keeps_the_selected_x_account(self):
        reply = build_account_check_reply({
            "_turn_message": "my threads get no reach", ACCOUNT_PLATFORM_KEY: "",
            "social_connection_platform": "x",
            "social_connection_username": "synthetic_handle",
        })
        assert "@synthetic_handle" in reply

    def test_selected_bluesky_gets_the_editions_checker_and_no_old_checker_link(self):
        reply = build_account_check_reply({
            "_turn_message": "Check my account",
            "social_connection_platform": "bluesky",
        })
        assert _names_checker(reply)
        assert _in_app_links(reply) <= {"/analytics"}

    def test_the_reply_offers_writing_as_the_alternative(self):
        assert "topic" in build_account_check_reply({}).lower()

    def test_ukrainian_account_check_uses_ukrainian_without_claiming_scan_ran(self):
        reply = build_account_check_reply({
            REPLY_LANGUAGE_KEY: "Ukrainian",
            "social_connection_platform": "threads",
            "social_connection_username": "me",
        })
        assert "Вибраний акаунт" in reply and "@me" in reply
        assert _names_checker(reply) and "](/analytics)" in reply
        assert "Profile Audit" not in reply and _in_app_links(reply) <= {"/analytics"}
        assert "Account Assistant" not in reply and "Shadowban Recovery" not in reply
        assert "I'm Postory's agent" not in reply
        assert "перевірив" not in reply

    @pytest.mark.parametrize("platform", ["threads", "x", ""])
    def test_account_check_link_targets_match_between_english_and_ukrainian(self, platform):
        import re

        def links(language):
            reply = build_account_check_reply({
                REPLY_LANGUAGE_KEY: language, "social_connection_platform": platform,
            })
            return set(re.findall(r"\]\((/[^)]+)\)", reply))

        assert links("English") == links("Ukrainian")

    @pytest.mark.parametrize("language", ["Russian", "English", ""])
    def test_the_router_language_picks_the_copy_never_the_letters(self, language):
        # A Cyrillic message the router read as Russian gets the English copy (the
        # one reviewed uk copy is for Ukrainian only), whatever letters it has.
        reply = build_account_check_reply(
            {"_turn_message": "Перевір мій акаунт", REPLY_LANGUAGE_KEY: language}
        )
        assert reply.startswith("I'm Postory's agent")


class TestTopiclessCreate:
    """20 sessions: "Create" (what the FE sends for an empty composer) produced
    invented hustle-culture posts for people whose account was about something
    else entirely."""

    def test_the_profile_note_follows_the_planners_topic_from_profile(self):
        norm = lambda p: NormalizedPlan(plan=p, total_posts=1, languages=[None], is_thread=False,
                                        thread_parts=None, char_limit=None, char_limit_desc=None)
        from_profile = PostPlan(brief="b", topic_from_profile=True)
        assert any("No topic was given" in n for n in _turn_notes({}, from_profile, norm(from_profile), 1))
        given = PostPlan(brief="b")
        assert not any("No topic was given" in n for n in _turn_notes({}, given, norm(given), 1))

    def test_a_bare_handle_is_not_treated_as_a_username_by_accident(self):
        assert looks_like_bare_handle("@oceanvibes")
        assert looks_like_bare_handle("studio_roe")
        assert not looks_like_bare_handle("Create")
        assert not looks_like_bare_handle("followers")
        assert not looks_like_bare_handle("https://x.com/someone")

    def test_the_profile_block_carries_bio_and_niches(self):
        state = {
            "social_connection_username": "krsnasgr",
            "social_connection_platform": "x",
            "_social_connection_data": {"bio": "Ships indie software", "enriched_bio": "AI agents, testing"},
        }
        profile = build_creator_profile(state)
        assert "krsnasgr" in profile and "Ships indie software" in profile
        assert "AI agents, testing" in profile

    def test_nothing_known_yields_an_empty_block(self):
        assert build_creator_profile({}) == ""


class TestTheTurnSaysWhatItDecided:
    """"Created!" was the entire vocabulary. A turn that chose the topic,
    replaced five hand-edited posts, or clamped 15 down to 10 said the same
    word, and the user's next move was to leave."""

    def _norm(self, plan: PostPlan) -> NormalizedPlan:
        return NormalizedPlan(
            plan=plan, total_posts=3, languages=[None], is_thread=False,
            thread_parts=None, char_limit=500, char_limit_desc="d",
        )

    def test_a_self_chosen_topic_is_disclosed(self):
        plan = PostPlan(brief="b", topic_from_profile=True)
        notes = _turn_notes({}, plan, self._norm(plan), 3)
        assert any("No topic was given" in n for n in notes)

    def test_a_self_chosen_topic_is_not_claimed_when_nothing_was_written(self):
        plan = PostPlan(brief="b", topic_from_profile=True)
        assert _turn_notes({}, plan, self._norm(plan), 0) == []

    def test_replaced_posts_are_counted_and_offered_back(self):
        notes = _turn_notes({"_turn_archived_count": 5}, PostPlan(brief="b"), self._norm(PostPlan(brief="b")), 3)
        assert any("5 earlier posts" in n and "restore" in n for n in notes)

    def test_one_replaced_post_is_offered_back_as_it(self):
        notes = _turn_notes({"_turn_archived_count": 1}, PostPlan(brief="b"), self._norm(PostPlan(brief="b")), 1)
        assert notes == ['Replaced 1 earlier post — say "restore" to bring it back.']

    def test_several_replaced_posts_are_offered_back_as_them(self):
        notes = _turn_notes({"_turn_archived_count": 3}, PostPlan(brief="b"), self._norm(PostPlan(brief="b")), 3)
        assert notes == ['Replaced 3 earlier posts — say "restore" to bring them back.']

    def test_an_offered_archive_is_disclosed_with_the_button(self):
        """The user asked in words to replace their posts: the new ones were added
        and the offer under the reply lists the earlier ones its button archives."""
        offer = {"offer_id": "o1", "kind": "create", "posts": [{"session_post_id": "p1", "preview": "one"},
                                                               {"session_post_id": "p2", "preview": "two"}]}
        state = {"_turn_archive_offered": 2, "_archive_offer": offer}
        notes = _turn_notes(state, PostPlan(brief="b"), self._norm(PostPlan(brief="b")), 3)
        assert len(notes) == 1
        assert notes[0].startswith("Kept your 2 earlier posts and added the new ones alongside.\n\n")
        assert "- one\n- two" in notes[0] and "Archive 2 posts" in notes[0]

    def test_the_offer_note_agrees_with_one_new_post(self):
        notes = _turn_notes({"_turn_archive_offered": 1}, PostPlan(brief="b"), self._norm(PostPlan(brief="b")), 1)
        assert len(notes) == 1 and "earlier post and added the new one" in notes[0]

    def test_no_offer_note_when_nothing_was_written(self):
        assert _turn_notes({"_turn_archive_offered": 2}, PostPlan(brief="b"), self._norm(PostPlan(brief="b")), 0) == []

    def test_a_clamped_count_is_admitted(self):
        plan = PostPlan(brief="b", count=15, count_explicit=True)
        notes = _turn_notes({}, plan, self._norm(plan), 10)
        assert any(str(MAX_COUNT) in n and "15" in n for n in notes)

    def test_no_note_speaks_in_the_first_person_past(self):
        """uk/ru gender a first-person past tense: "I replaced" came out as
        «…». Every note is phrased without it."""
        plan = PostPlan(brief="b", count=15, count_explicit=True, web_search_query="q",
                        topic_from_profile=True)
        state = {
            "_turn_archived_count": 3,
            "_turn_archive_offered": 2, "_turn_message": "write new ones instead",
        }
        notes = _turn_notes(state, plan, self._norm(plan), 10)
        assert len(notes) == 5
        assert not [n for n in notes if re.search(r"\bI\b(?!'ll)", n)]

    def test_a_quiet_turn_says_nothing(self):
        assert _turn_notes({}, PostPlan(brief="b"), self._norm(PostPlan(brief="b")), 3) == []

    def test_an_image_asked_for_owes_no_note_its_draw_says_what_came_of_it(self):
        plan = PostPlan(brief="b", media_request="generate")
        assert _turn_notes({}, plan, self._norm(plan), 1) == []
        assert _turn_notes({}, plan, self._norm(plan), 0) == []

    def test_attachment_question_gets_only_add_media_guidance(self):
        plan = PostPlan(brief="b", media_request="attach")
        note = _turn_notes({}, plan, self._norm(plan), 1)
        assert len(note) == 1
        assert "Add media" in note[0]
        assert "Make image" not in note[0]

    def test_the_media_note_is_english_whatever_the_message(self):
        # finalize localizes every note into the router's reply language.
        plan = PostPlan(brief="b", media_request="attach")
        note = _turn_notes({"_turn_message": "Куди додати своє фото?"}, plan, self._norm(plan), 1)
        assert note == ["Add your own image or video with Add media on the post card."]


class TestRestoreUndoesTheLastRemoval:
    """`archive_first` wiped hand-edited posts in 9 sessions with no way back."""

    def test_the_newest_archive_batch_comes_back_together(self):
        state = {
            "posts": [{"id": "new"}],
            "archived_posts": [
                {"id": "old", "archived_at": "2026-01-01"},
                {"id": "b", "archived_at": "2026-02-02"},
                {"id": "c", "archived_at": "2026-02-02"},
            ],
        }
        assert restore_last_archived_core(state)["restored_count"] == 2
        assert [p["id"] for p in state["posts"]] == ["new", "b", "c"]
        assert [p["id"] for p in state["archived_posts"]] == ["old"]
        assert all(p["archived_at"] is None for p in state["posts"] if p["id"] in ("b", "c"))

    def test_nothing_to_restore_is_said_plainly(self):
        result = restore_last_archived_core({"archived_posts": []})
        assert result["success"] is False and "restore" in result["error"]


class TestCharLimitPrecedence:
    """The effective limit was min() of three sources, so a post type's
    description silently overrode the number the user had just typed."""

    def test_a_limit_the_user_just_asked_for_wins_outright(self):
        state = {"char_limit": 280, "post_type": {"slug": "one_liner"}}
        assert resolve_char_limit(state, 500) == (500, "user-requested (500 chars)")

    def test_standing_settings_still_take_the_stricter_one(self):
        norm = normalize_plan({"char_limit": 280, "post_type": {"slug": "one_liner"}}, PostPlan(brief="b"))
        assert norm.char_limit == 150 and "One-Liner" in norm.char_limit_desc

    def test_nothing_set_leaves_it_to_the_default_ceiling(self):
        assert resolve_char_limit({}, None) == (None, None)
        norm = normalize_plan({}, PostPlan(brief="b"))
        assert norm.char_limit == DEFAULT_MAX_CHARS
        assert norm.char_limit_is_default is True

    def test_a_long_block_the_user_typed_keeps_its_room(self):
        plan = PostPlan(brief="b", sub_mode="FORMAT", source_text="x" * (DEFAULT_MAX_CHARS + 1))
        assert normalize_plan({}, plan).char_limit is None


class TestSelectionScopeIsEnforcedInCode:
    """"Everything applies ONLY to the selected post" was prompt text in three
    context nodes and nothing in code."""

    def _ops(self, *ids):
        return [EditOperation(post_id=i, op="polish", instruction="x") for i in ids]

    def test_a_fan_out_past_the_selection_is_trimmed(self):
        kept = _scope_to_selection({"selected_post_id": "a"}, self._ops("a", "b", "c"))
        assert [op.post_id for op in kept] == ["a"]

    def test_one_explicit_reference_to_another_post_survives(self):
        """"make the second one shorter" while post 1 is selected is legitimate."""
        kept = _scope_to_selection({"selected_post_id": "a"}, self._ops("b"))
        assert [op.post_id for op in kept] == ["b"]

    def test_without_a_selection_nothing_is_trimmed(self):
        kept = _scope_to_selection({}, self._ops("a", "b"))
        assert [op.post_id for op in kept] == ["a", "b"]

    def test_a_target_quoted_this_turn_lifts_the_scope(self):
        state = {"selected_post_id": "a", "_turn_message": "make both shorter"}
        kept = _scope_to_selection(state, self._ops("a", "b"), "both")
        assert [op.post_id for op in kept] == ["a", "b"]

    def test_a_target_quote_from_another_turn_does_not(self):
        state = {"selected_post_id": "a", "_turn_message": "make it shorter"}
        kept = _scope_to_selection(state, self._ops("a", "b"), "both")
        assert [op.post_id for op in kept] == ["a"]

    def test_a_plan_that_names_none_of_the_selection_is_left_alone(self):
        kept = _scope_to_selection({"selected_post_id": "z"}, self._ops("a", "b"))
        assert [op.post_id for op in kept] == ["a", "b"]

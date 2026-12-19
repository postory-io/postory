"""Graph engine: the deterministic pre-writer steps of the CREATE branch.

Everything here runs BEFORE a single token is generated and each piece decides
something irreversible or expensive: `_apply_archive` moves the user's posts out
of the active list, `_resolve_writer_slug` picks who writes (and whether the DB
is touched at all), and `normalize_plan`'s clamps bound how many paid writer runs
one turn can fan out to.

Split from `test_graph_dispatch.py` on the 500-line rule.
"""

import pytest

from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.dispatch import _apply_archive, _resolve_writer_slug
from app.agents.graph.pipeline.plan_language import _language_names
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY


def _state(**extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": []}
    state.update(extra)
    return state


def _posts(n):
    return [{"id": f"p{i}", "post": f"post {i}"} for i in range(1, n + 1)]


@pytest.mark.parametrize("message, quote", [
    ("Write one more post about pricing", "one more post"),
    ("Ещё один пост про кофе", "ещё один пост"),
    ("Напиши мені ще один пост", "ще один пост"),
])
def test_a_quoted_one_more_count_makes_one_post(message, quote):
    # "One more" is the planner's count=1 (its prompt rule), checked by its quote.
    plan = PostPlan(brief="topic", count=1, count_explicit=True, count_quote=quote)
    normalized = normalize_plan(_state(_turn_message=message), plan)
    assert normalized.total_posts == 1
    assert normalized.plan.sub_mode == "CREATE"
    assert normalized.plan.source_text == ""


@pytest.mark.parametrize("message", [
    "Напиши пост про маркетинг.",
    "Тепер створи 2 пости про каву. Коротко!",
    "Зараз, будь ласка, згенеруй пост про найм. Без води.",
    "Создай пост про кофе.",
    "Сгенерируй три поста про продажи. Без выдумок.",
    "Напишіть пост про онбординг.",
    "One more post about pricing.",
    "Ще один пост про каву.",
])
def test_ukrainian_russian_and_one_more_commands_are_not_raw_post_text(message):
    plan = normalize_plan(_state(_turn_message=message), PostPlan(brief="topic")).plan
    assert plan.sub_mode == "CREATE"
    assert plan.source_text == ""


@pytest.mark.parametrize("message", [
    "Сьогодні я запустив новий тариф і вже маю перших клієнтів. Що думаєте?",
    "Я три роки писав код без тестів. Більше ніколи.",
    "Пишу цей пост з потяга. Нарешті відпустка.",
    "Сегодня я переписал тариф, и клиенты наконец видят цену до регистрации, а не после второго письма.",
    "I shipped the new pricing page today. What do you think?",
    "Сьогодні запустив тариф.\nПерший клієнт уже відгукнувся.",
    "Ще один момент: я сьогодні запустив тариф.",
])
def test_the_planners_from_text_on_pasted_prose_stands(message):
    planned = PostPlan(brief="topic", sub_mode="FROM_TEXT", source_text=message)
    plan = normalize_plan(_state(_turn_message=message), planned).plan
    assert plan.sub_mode == "FROM_TEXT"
    assert plan.source_text == message


@pytest.mark.parametrize("message", ["Regenerate it.", "Перепиши його з нуля, зовсім інакше."])
def test_selected_recreate_does_not_use_the_command_as_source_text(message):
    state = _state(_turn_message=message, posts=_posts(1), selected_post_id="p1")
    plan = normalize_plan(state, PostPlan(brief="topic", archive_first="selected"))
    assert plan.total_posts == 1
    assert plan.plan.sub_mode == "CREATE"
    assert plan.plan.source_text == ""


@pytest.mark.parametrize("message, expected", [
    ("Ще один момент: напиши пости про маркетинг", DEFAULT_COUNT),
    ("one more thing — write posts about pricing", DEFAULT_COUNT),
    ("add more posts", DEFAULT_COUNT),
    ("Напиши пости про маркетинг", DEFAULT_COUNT),
    ("ще 3 пости", 3),
    ("two more posts", 2),
    ("Write posts about how founders can support one another.", DEFAULT_COUNT),
    ("Write posts about why one bad hire leads to another.", DEFAULT_COUNT),
    ("One more: I shipped pricing today.", DEFAULT_COUNT),
    ("Write posts about why one more LinkedIn post won't fix your funnel", DEFAULT_COUNT),
    ("Write a few posts reacting to another viral Threads post", DEFAULT_COUNT),
])
def test_no_word_in_the_message_changes_the_planners_count(message, expected):
    explicit = message in {"ще 3 пости", "two more posts"}
    plan = PostPlan(brief="topic", count=expected if explicit else 0, count_explicit=explicit,
                    count_quote=message if explicit else "")
    assert normalize_plan(_state(_turn_message=message), plan).total_posts == expected


def test_one_more_still_means_one_per_configured_language():
    state = _state(_turn_message="Write one more post about pricing",
                   language=[{"name": "English"}, {"name": "Ukrainian"}])
    assert normalize_plan(state, PostPlan(brief="pricing")).total_posts == 2


class TestApplyArchive:
    """The one destructive step in the CREATE branch. Its return value is also
    what tells finalize a pure-remove turn did real work, so an under-count
    reports "Failed" after the posts are already gone."""

    def test_archive_all_empties_the_active_list_on_the_recreate_button(self):
        state = _state(posts=_posts(3), _turn_message="Recreate", **{TURN_INTENT_KEY: RECREATE_INTENT})
        assert _apply_archive(state, PostPlan(brief="x", archive_first="all")) == 3
        assert state["posts"] == []
        assert [p["id"] for p in state["archived_posts"]] == ["p1", "p2", "p3"]

    @pytest.mark.parametrize(
        "turn_message",
        [
            "regenerate all of these",
            "replace my posts with new ones about tea",
            "delete all",
            "summarize https://example.com/article",
            "make it punchier",
            "",
        ],
    )
    def test_no_text_wipes_the_board(self, turn_message):
        """The planner sees pages, search results
        and the user's own pasted text, so its archive_first="all" is a proposal.
        No message authorizes it, the user's typed words included:
        only the Recreate button does, and a typed request gets the offer button."""
        state = _state(posts=_posts(3), _turn_message=turn_message)
        assert _apply_archive(state, PostPlan(brief="x", archive_first="all")) == 0
        assert [p["id"] for p in state["posts"]] == ["p1", "p2", "p3"]

    def test_the_gate_does_not_touch_the_selected_branch(self):
        """"remove it" / "delete it" carry no recreate wording at all, so gating
        `selected` on the same regex would silently kill every pure-remove."""
        state = _state(posts=_posts(2), selected_post_id="p1", _turn_message="remove it")
        assert _apply_archive(state, PostPlan(brief="x", archive_first="selected")) == 1

    @pytest.mark.parametrize(
        "selected_id",
        [None, "does-not-exist", "none"],
        ids=["no-selection", "unknown-id", "literal-none-string"],
    )
    def test_selected_archive_is_a_no_op_without_a_real_target(self, selected_id):
        """archive_first="selected" arrives from an LLM. When the selection is
        missing, stale, or the *string* "none" (a shape gemini-flash emits),
        nothing may be archived — the alternative is deleting an arbitrary post."""
        state = _state(posts=_posts(2), selected_post_id=selected_id)
        before = [p["id"] for p in state["posts"]]
        assert _apply_archive(state, PostPlan(brief="x", archive_first="selected")) == 0
        assert [p["id"] for p in state["posts"]] == before
        assert state.get("archived_posts", []) == []


class TestResolveWriterSlug:
    def test_session_slug_wins_and_never_queries_the_db(self, monkeypatch):
        """The DB lookup runs on every CREATE turn that has no configured model.
        When the session HAS one, skipping the query is the difference between a
        free dispatch and a round-trip per generation — and the stored slug is a
        legacy versioned one that must be normalized before it reaches
        _get_config (which silently falls back to sonnet on a miss)."""
        def _boom():
            raise AssertionError("get_active_model_slugs must not be called")

        monkeypatch.setattr(dispatch, "get_active_model_slugs", _boom)
        assert _resolve_writer_slug(_state(models={"slug": "grok-4-5"})) == "grok"

    @pytest.mark.parametrize(
        "active, expected", [(["sonnet", "opus"], "sonnet"), ([], None)]
    )
    def test_falls_back_to_the_first_active_model(self, monkeypatch, active, expected):
        """`None` here is the guard that stops create_dispatch_node before it
        archives anything — an empty registry must produce None, not an
        IndexError inside a Celery worker."""
        monkeypatch.setattr(dispatch, "get_active_model_slugs", lambda: active)
        assert _resolve_writer_slug(_state()) == expected


class TestNormalizePlanCounts:
    def test_explicit_count_survives_archive_first_selected(self):
        """"regenerate the selected one" forces count=1, but an explicit
        "give me 4 different versions of this" must not be collapsed to one —
        the user asked for a number and paid for a number."""
        plan = PostPlan(brief="x", count=4, count_explicit=True, archive_first="selected")
        norm = normalize_plan(_state(posts=_posts(1), selected_post_id="p1"), plan)
        assert norm.total_posts == 4

    def test_the_count_clamp_is_per_language_not_per_turn(self):
        """MAX_COUNT=10 bounds `count`, but `total = count x len(languages)` is
        NOT bounded — "write 25 posts" on a 5-language config buys FIFTY paid
        writer runs inside ONE billed generation. That is today's contract; pin
        the arithmetic so any future cap (or removal of one) is a visible,
        deliberate change rather than a spend incident."""
        state = _state(language=[{"name": n} for n in
                                 ("English", "Spanish", "French", "German", "Polish")],
                       _turn_message="write 25 posts")
        norm = normalize_plan(state, PostPlan(brief="x", count=25, count_explicit=True,
                                              count_quote="25 posts"))
        assert norm.total_posts == 50
        assert len(norm.languages) == 5

    @pytest.mark.parametrize(
        "requested, expected", [(1, 2), (40, 25), (None, None)]
    )
    def test_thread_part_count_is_clamped(self, requested, expected):
        """A 1-part "thread" is a single post the validator can never satisfy
        (it rejects `parts` of length 1 forever); a 40-part one is 40 paid parts
        in a single generation."""
        state = _state(social_connection_platform="x")
        norm = normalize_plan(
            state, PostPlan(brief="x", is_thread=True, thread_parts=requested)
        )
        assert norm.thread_parts == expected

    def test_thread_is_honoured_when_no_account_is_selected(self):
        """Refusal is only correct when we KNOW the platform can't thread. With
        no account selected, refusing would break every thread request made
        before connecting an account."""
        norm = normalize_plan(
            _state(social_connection_platform=None), PostPlan(brief="x", is_thread=True)
        )
        assert norm.is_thread is True
        assert norm.thread_refusal_note == ""


class TestLanguageNames:
    @pytest.mark.parametrize(
        "value, expected",
        [
            ({"name": "English"}, ["English"]),                       # legacy single dict
            ([{"name": "English"}, {"name": "Spanish"}], ["English", "Spanish"]),
            (None, [None]),
            ("English", [None]),                                      # legacy plain string
        ],
    )
    def test_shapes(self, value, expected):
        """total = count x len(languages): a shape that wrongly parses as two
        languages doubles the paid writer runs for one billed generation."""
        assert _language_names(_state(language=value)) == expected


class TestOutputLanguage:
    """An explicit chat language survives a planner turn with no named language."""

    @pytest.mark.parametrize("session_language", [[], None])
    def test_named_language_is_used_when_the_session_has_none(self, session_language):
        plan = PostPlan(brief="x", output_language="English")
        norm = normalize_plan(_state(language=session_language), plan)
        assert norm.languages == ["English"]
        assert norm.total_posts == DEFAULT_COUNT

    def test_configured_session_languages_win(self):
        state = _state(language=[{"name": "Polish"}, {"name": "German"}])
        norm = normalize_plan(state, PostPlan(brief="x", output_language="English"))
        assert norm.languages == ["Polish", "German"]

    def test_a_language_this_message_names_beats_the_configured_ones_for_its_request(self):
        """Words over buttons, for that request; a skill's, an earlier message's and an AI app's do not."""
        plan = PostPlan(brief="x", output_language="Spanish", output_language_quote="in Spanish")
        state = _state(language=[{"name": "Polish"}, {"name": "German"}], _turn_message="A post about tea in Spanish")
        assert normalize_plan(state, plan.model_copy()).languages == ["Spanish"]
        assert state["language"] == [{"name": "Polish"}, {"name": "German"}]
        state["_turn_message"] = "Another one"
        assert normalize_plan(state, PostPlan(brief="x")).languages == ["Polish", "German"]
        assert normalize_plan(state, plan.model_copy()).languages == ["Polish", "German"]  # an earlier message's words
        skill = {"id": "s", "slug": "s", "kind": "general", "instructions": "Write in Spanish", "auto": False}
        state["_active_skills"] = [skill]
        assert normalize_plan(state, plan.model_copy()).languages == ["Polish", "German"]
        state.update(_turn_message="A post about tea in Spanish", _turn={"mcp_run": True})
        assert normalize_plan(state, plan.model_copy()).languages == ["Polish", "German"]

    def test_explicit_language_persists_past_conversation_tail_and_can_change(self):
        state = _state(language=[], _turn_message="These posts should be in English")
        assert normalize_plan(state, PostPlan(brief="x", output_language="English",
                                              output_language_quote="in English")).languages == ["English"]
        assert state["_chat_output_language"] == "English"
        state["_turn_message"] = "Напиши ще один пост про маркетинг"
        assert normalize_plan(state, PostPlan(brief="x")).languages == ["English"]
        state["_turn_message"] = "Тепер пиши українською"
        assert normalize_plan(state, PostPlan(brief="x", output_language="Ukrainian",
                                              output_language_quote="українською")).languages == ["Ukrainian"]
        assert state["_chat_output_language"] == "Ukrainian"

    def test_configured_language_still_wins_over_chat_memory(self):
        state = _state(language=[{"name": "Polish"}], _chat_output_language="English")
        assert normalize_plan(state, PostPlan(brief="x")).languages == ["Polish"]

    def test_model_inferred_language_is_not_saved(self):
        state = _state(language=[], _turn_message="One more post about coffee")
        assert normalize_plan(state, PostPlan(brief="x", output_language="English")).languages == ["English"]
        assert "_chat_output_language" not in state

    @pytest.mark.parametrize("language,message,quote", [
        ("english", "These posts should be in English", "in english"),
        ("English", "Напиши пости англійською", "англійською"),
        ("Spanish", "Write these in Spanish", "in Spanish"),
    ])
    def test_a_language_quoted_from_this_turn_is_saved(self, language, message, quote):
        state = _state(language=[], _turn_message=message)
        normalize_plan(state, PostPlan(brief="x", output_language=language,
                                       output_language_quote=quote))
        assert state["_chat_output_language"] == language.title()

    def test_a_language_quoted_from_an_earlier_turn_is_not_saved(self):
        state = _state(language=[], _turn_message="Write two more posts")
        normalize_plan(state, PostPlan(brief="x", output_language="Spanish",
                                       output_language_quote="in Spanish"))
        assert "_chat_output_language" not in state

    @pytest.mark.parametrize("archive_first,count_explicit,count", [
        ("all", False, 0), ("selected", True, 0),
    ])
    def test_wipe_and_pure_remove_do_not_save_language(self, archive_first, count_explicit, count):
        state = _state(language=[], _turn_message="Write in English")
        normalize_plan(state, PostPlan(
            brief="x", output_language="English", output_language_quote="in English",
            archive_first=archive_first,
            count_explicit=count_explicit, count=count,
        ))
        assert "_chat_output_language" not in state

    @pytest.mark.parametrize("raw", [None, "", "null", "  None "])
    def test_unnamed_language_leaves_the_writer_on_the_user(self, raw):
        plan = PostPlan(brief="x", output_language=raw)
        assert plan.output_language is None
        assert normalize_plan(_state(language=[]), plan).languages == [None]


class TestSelectedRecreateConstraints:
    @pytest.mark.parametrize("message, quote", [
        ("Пересоздай, не более 200 символов", "не более 200 символов"),
        ("Пересоздай, не больше 200 знаков", "не больше 200 знаков"),
    ])
    def test_a_quoted_recreate_limit_wins_over_stored_limit(self, message, quote):
        state = _state(posts=[{"id": "p2", "post": "Text", "requested_char_limit": 300}],
                       selected_post_id="p2", _turn_message=message)
        norm = normalize_plan(state, PostPlan(brief="x", archive_first="selected", length_counts="post_characters", user_char_limit=200,
                                              char_limit_quote=quote))
        assert norm.char_limit == norm.plan.user_char_limit == 200

    def test_bare_recreate_inherits_selected_limit_and_source_language(self):
        state = _state(
            posts=[{"id": "p2", "post": "An English post", "requested_char_limit": 300}],
            selected_post_id="p2", _turn_message="Recreate", language=[],
            _chat_output_language="Ukrainian",
        )
        plan = PostPlan(brief="x", archive_first="selected", length_counts="post_characters", user_char_limit=450,
                        output_language="Ukrainian")

        norm = normalize_plan(state, plan)

        assert norm.plan.user_char_limit == norm.char_limit == 300
        assert norm.languages == [None]
        assert norm.recreate_source_text == "An English post"

    def test_explicit_current_turn_limit_and_language_win(self):
        state = _state(
            posts=[{"id": "p2", "post": "An English post", "requested_char_limit": 300}],
            selected_post_id="p2", _turn_message="Recreate it in Spanish under 200 characters",
        )
        norm = normalize_plan(state, PostPlan(
            brief="x", archive_first="selected", length_counts="post_characters", user_char_limit=200, output_language="Spanish",
            char_limit_quote="under 200 characters", output_language_quote="in Spanish",
        ))
        assert (norm.plan.user_char_limit, norm.languages, norm.recreate_source_text) == (
            200, ["Spanish"], "An English post",
        )

    def test_post_number_is_not_a_character_limit(self):
        state = _state(
            posts=[{"id": "p2", "post": "An English post", "requested_char_limit": 300}],
            selected_post_id="p2", _turn_message="Recreate post 2", language=[],
        )
        norm = normalize_plan(state, PostPlan(
            brief="x", archive_first="selected", length_counts="post_characters", user_char_limit=450,
            output_language="Ukrainian",
        ))
        assert norm.char_limit == 300
        assert norm.languages == [None]
        assert norm.recreate_source_text == "An English post"

    def test_explicit_post_count_is_not_a_character_limit(self):
        state = _state(
            posts=[{"id": "p2", "post": "English", "requested_char_limit": 300}],
            selected_post_id="p2", _turn_message="Recreate max 2 posts",
        )
        norm = normalize_plan(state, PostPlan(
            brief="x", archive_first="selected", count=2, count_explicit=True,
            length_counts="post_characters", user_char_limit=450,
        ))
        assert norm.char_limit == 300

    def test_the_recreate_button_on_a_selection_recreates_it(self):
        state = _state(
            posts=[{"id": "p2", "post": "English", "requested_char_limit": 300}],
            selected_post_id="p2", _turn_message="Recreate", **{TURN_INTENT_KEY: RECREATE_INTENT},
        )
        norm = normalize_plan(state, PostPlan(brief="x", archive_first="none", length_counts="post_characters", user_char_limit=450))
        assert norm.plan.archive_first == "selected"
        assert norm.char_limit == 300

    def test_the_recreate_button_with_no_selection_recreates_the_board(self):
        state = _state(posts=_posts(2), _turn_message="Recreate", **{TURN_INTENT_KEY: RECREATE_INTENT})
        assert normalize_plan(state, PostPlan(brief="x")).plan.archive_first == "all"

    @pytest.mark.parametrize("message", [
        "Recreate", "New rule of monetization: recreate your old posts",
        "the algorithm is completely different now",
    ])
    def test_typed_recreate_words_promote_nothing(self, message):
        """2 of 2 prod hits of the old regex were inside the user's own stories."""
        state = _state(posts=[{"id": "p2", "post": "x"}], selected_post_id="p2", _turn_message=message)
        assert normalize_plan(state, PostPlan(brief="x")).plan.archive_first == "none"

    def test_no_stored_limit_uses_default_ceiling(self):
        state = _state(posts=[{"id": "p2", "post": "English"}], selected_post_id="p2",
                       _turn_message="Recreate")
        norm = normalize_plan(state, PostPlan(brief="x", archive_first="selected", length_counts="post_characters", user_char_limit=450))
        assert norm.char_limit == 500 and norm.char_limit_is_default
        assert norm.plan.user_char_limit is None

    @pytest.mark.parametrize("selected_id", [None, "missing"])
    def test_missing_selected_post_leaves_planner_values(self, selected_id):
        state = _state(posts=[{"id": "p2", "post": "English"}], selected_post_id=selected_id,
                       _turn_message="Recreate at 450 characters")
        norm = normalize_plan(state, PostPlan(brief="x", archive_first="selected",
                                                    length_counts="post_characters", user_char_limit=450, output_language="Ukrainian",
                                                    char_limit_quote="450 characters"))
        assert norm.char_limit == 450
        assert norm.languages == ["Ukrainian"]

    def test_pure_remove_leaves_planner_values(self):
        state = _state(posts=[{"id": "p2", "post": "English", "requested_char_limit": 300}],
                       selected_post_id="p2", _turn_message="remove it, 450 chars max")
        norm = normalize_plan(state, PostPlan(brief="x", archive_first="selected", count=0,
                                                    count_explicit=True, length_counts="post_characters", user_char_limit=450,
                                                    char_limit_quote="450 chars max"))
        assert norm.total_posts == 0 and norm.char_limit == 450

    def test_configured_language_takes_precedence(self):
        state = _state(posts=[{"id": "p2", "post": "English"}], selected_post_id="p2",
                       _turn_message="Recreate", language=[{"name": "Polish"}])
        norm = normalize_plan(state, PostPlan(brief="x", archive_first="selected",
                                                    output_language="Ukrainian"))
        assert norm.languages == ["Polish"]
        # The writer still recreates the post itself, in the configured language.
        assert norm.recreate_source_text == "English"



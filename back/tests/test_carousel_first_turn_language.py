"""A carousel is one post, and a first turn has no "earlier" language.

A new user's first message asked for one 6-slide Instagram carousel in Brazilian
Portuguese. The planner read the six slides as no post count, the turn wrote the
default three separate posts, and the reply said the posts were in "the language
you chose earlier" — on the chat's first turn.
"""

import pytest

from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.carousel import CAROUSEL_MAX_CHARS, MAX_SLIDES, carousel_brief_section
from app.agents.graph.pipeline.planner import DEFAULT_MAX_CHARS, normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY
from app.agents.graph.summaries import NO_PRIOR_CONVERSATION

ASK = (
    "Create one Instagram carousel about coffee history. 6 slides: a cover, 4 facts, "
    "a final call to action. All visible text in Brazilian Portuguese."
)


def _state(message=ASK, **extra):
    state = {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [], "language": [],
        "_turn_message": message, "_turn_tail": NO_PRIOR_CONVERSATION,
        TURN_LANGUAGE_KEY: "English", REPLY_LANGUAGE_KEY: "English",
    }
    state.update(extra)
    return state


def _brief(norm, state):
    return build_brief(state, norm, 0, norm.total_posts, norm.languages[0], "", "", "", "")


class TestACarouselIsOnePost:
    def test_the_prod_plan_slides_without_a_post_count_make_one_post(self):
        # The planner's prod reading: six of something, no post count, no quote.
        norm = normalize_plan(_state(), PostPlan(brief="coffee", count=6, slides=6))
        assert norm.total_posts == 1
        assert norm.plan.slides == 6
        assert not norm.is_thread

    @pytest.mark.parametrize("quote", ["Instagram carousel", "one Instagram carousel"])
    def test_a_carousel_quoted_as_one_post_stands(self, quote):
        plan = PostPlan(brief="c", count=1, count_explicit=True, count_quote=quote, slides=6)
        assert normalize_plan(_state(), plan).total_posts == 1

    def test_the_slide_number_inside_the_quote_is_no_post_count(self):
        state = _state("Make a 6-slide Instagram carousel about coffee")
        plan = PostPlan(
            brief="c", count=1, count_explicit=True, count_quote="6-slide Instagram carousel", slides=6,
        )
        norm = normalize_plan(state, plan)
        assert norm.total_posts == 1
        assert norm.plan.count_explicit

    def test_five_carousels_stay_five_posts(self):
        state = _state("Write 5 carousels about coffee, 6 slides each")
        plan = PostPlan(brief="c", count=5, count_explicit=True, count_quote="5 carousels", slides=6)
        norm = normalize_plan(state, plan)
        assert norm.total_posts == 5
        assert norm.plan.slides == 6

    def test_the_slide_number_never_quotes_a_count_above_one(self):
        # The slide exemption covers a count of one alone: 2 is not in the quote,
        # so the count falls back — and a carousel's fallback is one post.
        state = _state("Make a 6-slide Instagram carousel about coffee")
        plan = PostPlan(brief="c", count=2, count_explicit=True, count_quote="6-slide Instagram carousel", slides=6)
        assert normalize_plan(state, plan).total_posts == 1

    def test_a_thread_ignores_slides(self):
        state = _state("write a 5-part thread about coffee")
        plan = PostPlan(brief="c", is_thread=True, thread_parts=5, slides=5)
        norm = normalize_plan(state, plan)
        assert norm.total_posts == 1 and norm.is_thread and norm.thread_parts == 5
        assert norm.plan.slides is None

    @pytest.mark.parametrize("slides, expected", [(None, None), (0, None), (1, None), (6, 6), (40, MAX_SLIDES)])
    def test_slides_are_clamped(self, slides, expected):
        norm = normalize_plan(_state(), PostPlan(brief="c", slides=slides))
        assert norm.plan.slides == expected

    def test_without_slides_the_default_count_is_unchanged(self):
        assert normalize_plan(_state("write posts about tea"), PostPlan(brief="tea")).total_posts == DEFAULT_COUNT

    def test_the_carousel_gets_room_for_its_slides_and_never_past_the_caption_cap(self):
        six = normalize_plan(_state(), PostPlan(brief="c", slides=6))
        assert DEFAULT_MAX_CHARS < six.char_limit <= CAROUSEL_MAX_CHARS
        assert six.char_limit_is_default
        many = normalize_plan(_state(), PostPlan(brief="c", slides=20))
        assert many.char_limit == CAROUSEL_MAX_CHARS

    def test_a_platform_cap_still_wins(self):
        state = _state(social_connection_platform="bluesky")
        assert normalize_plan(state, PostPlan(brief="c", slides=6)).char_limit == 300

    def test_the_writer_lays_out_the_slides_in_one_text(self):
        state = _state()
        norm = normalize_plan(state, PostPlan(brief="c", slides=6, output_language="Portuguese"))
        brief = _brief(norm, state)
        assert "## Carousel" in brief
        assert "EXACTLY 6 slides" in brief
        assert brief.index("## Carousel") < brief.index("## Character limit")

    def test_the_slide_markers_are_numbers_with_no_english_label(self):
        # A reported case asked for no English in the visible text: a "Slide 1 — Cover"
        # label example came back as "Slide 1 — Portada" in a Spanish carousel.
        section = carousel_brief_section(6)
        assert '"1/6", "2/6" … "6/6"' in section
        assert "Slide 1" not in section
        assert "Never a word such as" in section

    def test_the_markers_yield_to_a_user_who_asked_for_no_slide_numbers(self):
        assert "Where the user asked for no slide numbers, no marker at all" in carousel_brief_section(6)

    def test_no_carousel_section_for_a_plain_post_or_a_thread(self):
        state = _state("write a post about tea")
        plain = normalize_plan(state, PostPlan(brief="tea", count=1, count_explicit=True, count_quote="a post"))
        assert "## Carousel" not in _brief(plain, state)
        thread_state = _state("write a 5-part thread about tea")
        thread = normalize_plan(thread_state, PostPlan(brief="t", is_thread=True, thread_parts=5, slides=5))
        assert "## Carousel" not in _brief(thread, thread_state)


class TestFirstTurnLanguageIsNotEarlier:
    def test_a_first_turn_unquoted_language_has_no_chose_earlier_note(self):
        # Prod: the planner named Portuguese but left output_language_quote empty.
        norm = normalize_plan(_state(), PostPlan(brief="c", slides=6, output_language="Portuguese"))
        assert norm.languages == ["Portuguese"]
        assert norm.sticky_language is None

    def test_a_first_turn_with_no_tail_key_has_no_note_either(self):
        state = _state()
        del state["_turn_tail"]
        norm = normalize_plan(state, PostPlan(brief="c", output_language="Portuguese"))
        assert norm.sticky_language is None

    def test_a_language_from_an_earlier_turn_is_still_named(self):
        state = _state("write 1 post about tea", _turn_tail="User: posts in Portuguese please\nAssistant: Done")
        norm = normalize_plan(state, PostPlan(brief="tea", output_language="Portuguese"))
        assert norm.sticky_language == "Portuguese"

    def test_a_remembered_chat_language_is_still_named(self):
        state = _state("write 1 post about tea", _chat_output_language="Portuguese")
        norm = normalize_plan(state, PostPlan(brief="tea", count=1, count_explicit=True))
        assert norm.sticky_language == "Portuguese"

    def test_a_quoted_first_turn_language_is_remembered_with_no_note(self):
        state = _state()
        norm = normalize_plan(state, PostPlan(
            brief="c", slides=6, output_language="Portuguese",
            output_language_quote="in Brazilian Portuguese",
        ))
        assert norm.sticky_language is None
        assert state["_chat_output_language"] == "Portuguese"

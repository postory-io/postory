"""A carousel asked for is drawn as real slides — N images on one post.

Stubs only (no model, no image provider): the mode and clamp from structured facts,
the writer's slide contract, the slide prompt, the room check's JPEG, the hourly
room for a whole deck, the saved draft's slide check, and a deck never taking over
an old calendar entry or its media.
"""

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import carousel
from app.agents.graph.pipeline.carousel_draw import SLIDE_PROMPT_CHARS, slide_alt, slide_prompt, verify_copy
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.graph.pipeline.writers import parse_writer_output
from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY
from app.agents.graph.summaries import NO_PRIOR_CONVERSATION
from app.agents.shared.constants import TURN_RECORD_KEY

ASK = "Make a 5-slide Instagram carousel on how we bake sourdough"


def _state(message=ASK, platform="instagram", sent=True, **extra):
    state = {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [], "language": [],
        "_turn_message": message, "_turn_tail": NO_PRIOR_CONVERSATION,
        TURN_LANGUAGE_KEY: "English", REPLY_LANGUAGE_KEY: "English",
        "social_connection_platform": platform,
    }
    if sent:
        state[carousel.SENT_MESSAGE_KEY] = message
    state.update(extra)
    return state


def _plan(slides=5, quote="5-slide Instagram carousel", media="draw", **extra):
    return PostPlan(brief="sourdough", count=1, count_explicit=True, count_quote=quote, slides=slides,
                    slides_quote=quote, slide_media=media, **extra)


class TestMode:
    def test_a_carousel_the_user_asked_for_is_drawn(self):
        norm = normalize_plan(_state(), _plan())
        assert (norm.slide_mode, norm.plan.slides, norm.slide_note) == ("draw", 5, "")
        assert norm.total_posts == 1
        assert not norm.link_reply  # a carousel's link stays in its caption

    def test_bluesky_takes_four_and_the_reply_says_so_x_takes_all(self):
        norm = normalize_plan(_state(platform="bluesky"), _plan())
        assert (norm.slide_mode, norm.plan.slides) == ("draw", 4)
        assert "Bluesky" in norm.slide_note and "4" in norm.slide_note
        norm = normalize_plan(_state(platform="x"), _plan())
        assert (norm.slide_mode, norm.plan.slides, norm.slide_note) == ("draw", 5, "")

    def test_ten_is_the_turn_cap(self):
        state = _state("Make a 14-slide Instagram carousel on sourdough")
        norm = normalize_plan(state, _plan(slides=14, quote="14-slide Instagram carousel"))
        assert (norm.slide_mode, norm.plan.slides) == ("draw", carousel.DRAW_MAX)

    def test_linkedin_draws_its_slides(self):
        # LinkedIn takes up to 20 images (multiImage), so its carousel is drawn.
        norm = normalize_plan(_state("Make a 5-slide carousel for LinkedIn", platform="linkedin"),
                              _plan(quote="5-slide carousel"))
        assert (norm.slide_mode, norm.plan.slides, norm.slide_note) == ("draw", 5, "")

    def test_a_one_image_network_draws_nothing_and_says_why(self):
        norm = normalize_plan(_state("Make a 5-slide carousel for YouTube", platform="youtube"),
                              _plan(quote="5-slide carousel"))
        assert norm.slide_mode == "text"
        assert "takes one image per post" in norm.slide_note

    def test_words_not_sent_this_turn_never_draw(self):
        # A source retry restored an older request into _turn_message: the sent words decide.
        state = _state(**{carousel.SENT_MESSAGE_KEY: "try again"})
        assert normalize_plan(state, _plan()).slide_mode == "text"

    def test_an_ai_app_run_writes_text_slides(self):
        state = _state(**{TURN_RECORD_KEY: {"mcp_run": True}})
        assert normalize_plan(state, _plan()).slide_mode == "text"

    def test_several_carousels_are_text_with_a_line(self):
        state = _state("Make 3 Instagram carousels on sourdough")
        plan = _plan(quote="3 Instagram carousels")
        plan.count = 3
        norm = normalize_plan(state, plan)
        assert norm.slide_mode == "text" and "one carousel at a time" in norm.slide_note

    def test_text_slides_asked_stay_text(self):
        assert normalize_plan(_state(), _plan(media="text")).slide_mode == "text"

    def test_a_carousel_asked_now_beats_the_thread_post_type(self):
        state = _state(post_type={"name": "Thread", "slug": "thread"})
        norm = normalize_plan(state, _plan())
        assert not norm.is_thread and norm.slide_mode == "draw"

    def test_no_carousel_keeps_everything_as_before(self):
        norm = normalize_plan(_state("write a post about tea"), PostPlan(brief="tea"))
        assert norm.slide_mode == "" and norm.plan.slides is None


class TestWriterContract:
    def _out(self, n=5, headline="Feed the starter"):
        return WriterOutput(text="cap", slides=[{"headline": headline, "body": "Twice a day.", "scene": "a jar"}] * n,
                            slide_style="warm film photo")

    def test_exactly_n_valid_slides_pass(self):
        assert len(carousel.valid_slides(self._out(), 5)) == 5

    @pytest.mark.parametrize("out", [
        WriterOutput(text="cap"),
        WriterOutput(text="cap", slides=[{"headline": "a"}] * 4),
        WriterOutput(text="cap", slides=[{"headline": "a"}] * 4 + [{"headline": " "}]),
    ])
    def test_a_wrong_count_or_a_missing_headline_fails(self, out):
        assert carousel.valid_slides(out, 5) is None

    def test_an_overlong_line_is_trimmed_to_its_whole_sentences_never_failed(self):
        # The 11-23 walk: one ~117-character line dropped the whole 5-slide deck twice.
        body = "Weak starter means weak rise. Feed it until it doubles in four to six hours before you mix the dough."
        out = WriterOutput(text="c", slides=[{"headline": "Mistake 1", "body": "Short."}] * 4
                           + [{"headline": "Mistake 2", "body": body + " Every time."}])
        slides = carousel.valid_slides(out, 5)
        assert len(slides) == 5 and slides[4]["body"] == body  # the two whole sentences that fit, not "Every time."

    def test_one_overlong_sentence_or_headline_is_cut_at_a_word_with_no_ellipsis(self):
        body = "Feed your starter until it doubles " + "and smells sweet and tangy " * 5
        out = WriterOutput(text="c", slides=[{"headline": "Your dough stays flat because of " + "this " * 10, "body": body}] * 2)
        first = carousel.valid_slides(out, 2)[0]
        assert len(first["body"]) <= carousel.BODY_CHARS and body.startswith(first["body"])
        assert not first["body"].endswith(("…", "...", " ")) and first["body"].split()[-1] in body.split()
        assert len(first["headline"]) <= carousel.HEADLINE_CHARS and first["headline"].endswith("this")

    def test_the_retry_names_the_wrong_slides(self):
        out = WriterOutput(text="c", slides=[{"headline": "a"}, {"headline": ""}, {"headline": "c"}, {"headline": ""}])
        feedback = carousel.slides_feedback(out, 5)
        assert "you returned 4 slides, not 5" in feedback and "slide 2, 4 have no headline" in feedback

    def test_a_long_scene_is_cut_not_failed(self):
        out = WriterOutput(text="c", slides=[{"headline": "h", "scene": "word " * 80}] * 2)
        assert len(carousel.valid_slides(out, 2)[0]["scene"]) <= carousel.SCENE_CHARS

    def test_the_fallback_lays_the_copy_out_as_text_slides(self):
        text = carousel.text_slides(self._out(3))
        assert text.startswith("1/3\nFeed the starter\nTwice a day.") and "3/3" in text

    @pytest.mark.parametrize("platform,swipe", [
        ("instagram", True), ("threads", True), ("tiktok", True), ("facebook", True),
        ("x", False), ("bluesky", False),
    ])
    @pytest.mark.parametrize("media", ["draw", "photos"])
    def test_the_call_to_action_says_swipe_only_where_the_network_swipes(self, platform, swipe, media):
        # The 11-23 X walk: "Swipe for the signs" under four images X shows as a 2×2 grid.
        norm = SimpleNamespace(slide_mode=media, plan=SimpleNamespace(slides=4), content_platform=platform)
        section = carousel.brief_section(norm)
        caption = next(line for line in section.splitlines() if line.startswith("- `text`"))
        assert ("a call to swipe or save" in caption) is swipe
        if not swipe:
            assert "look through the images" in caption and "never \"swipe\"" in caption
        if media == "draw":
            assert ("no slide asks to swipe" in section) is not swipe

    def test_both_parsers_keep_the_slides(self):
        raw = ('{"text": "cap", "parts": null, "slides": [{"headline": "A", "body": "", "scene": "s"}, '
               '{"headline": "B", "body": "", "scene": "s"}], "slide_style": "flat"}')
        for parsed in (parse_writer_output(raw), parse_writer_output(
                {"text": "cap", "slides": [{"headline": "A"}, {"headline": "B"}], "slide_style": "flat"})):
            assert [s.headline for s in parsed.slides] == ["A", "B"] and parsed.slide_style == "flat"


class TestSlidePrompt:
    SLIDE = {"headline": "Feed the starter", "body": "Twice a day, same time.", "scene": "a glass jar " * 30}

    def test_lettering_first_and_never_cut(self):
        prompt = slide_prompt(self.SLIDE, "warm film photo " * 40, follower=True)
        assert prompt.startswith('Draw exactly these words and no others')
        assert '"Feed the starter"' in prompt and '"Twice a day, same time."' in prompt
        assert len(prompt) <= SLIDE_PROMPT_CHARS

    def test_never_names_a_slide_or_its_number(self):
        prompt = slide_prompt({"headline": "Bake", "body": "", "scene": "oven"}, "flat", follower=False).casefold()
        assert "slide" not in prompt and "1/5" not in prompt

    def test_alt_is_headline_line_and_scene(self):
        assert slide_alt({"headline": "Bake", "body": "Hot oven", "scene": "a loaf"}) == "Bake. Hot oven. a loaf."


def test_a_second_drawn_slide_fits_a_tiktok_post():
    """A drawn image is a JPEG: the room check no longer refuses slide 2 on TikTok as a PNG."""
    from app.agents.graph.pipeline.image_offer_card import room_on

    post = {"id": "p1", "content_platform": "tiktok"}
    state = {"posts": [post], "_turn_post_media": {"p1": [{"id": "m1", "type": "image"}]}}
    from app.agents.graph.pipeline import post_media
    state[post_media.POST_MEDIA_KEY] = {"p1": [{"id": "m1", "type": "image"}]}
    _replace, line, refused = room_on(state, post, None)
    assert not refused, line


def test_verify_copy_needs_every_slide_in_order(monkeypatch):
    import app.agents.graph.pipeline.carousel_draw as cd
    import app.services.media as media

    shadow = [SimpleNamespace(id=i, status="uploaded") for i in ("a", "b", "c")]
    drafts = {
        "whole": [SimpleNamespace(copied_from_id=i, status="uploaded") for i in ("a", "b", "c")],
        "short": [SimpleNamespace(copied_from_id=i, status="uploaded") for i in ("a", "c")],
        "moved": [SimpleNamespace(copied_from_id=i, status="uploaded") for i in ("b", "a", "c")],
    }
    monkeypatch.setattr(cd, "_shadow_ids", lambda db, post: [m.id for m in shadow])
    monkeypatch.setattr(media, "get_post_media", lambda db, post_id: drafts[post_id])
    check = verify_copy(3)
    assert check(None, {}, SimpleNamespace(id="whole"))
    assert not check(None, {}, SimpleNamespace(id="short"))
    assert not check(None, {}, SimpleNamespace(id="moved"))


def test_a_deck_never_takes_over_an_old_entry_or_its_media():
    from app.agents.graph.pipeline.regeneration import DECK_KEPT_KEY, carry_entries, carry_media

    state = {
        "_pending_post:new": {"id": "new"},
        carousel.STAGE_KEY: {"new": {"mode": "draw"}},
    }
    old = {"id": "old", "saved_draft_id": "d1"}
    assert carry_entries(state, [old], ["new"]) == []
    assert "saved_draft_id" not in state["_pending_post:new"]
    assert state[DECK_KEPT_KEY] is True
    unsaved = {"id": "old2", "db_post_id": "shadow"}
    assert carry_media(state, [unsaved], ["new"]) == []


def test_photos_mode_too():
    from app.agents.graph.pipeline.regeneration import carry_entries

    state = {"_pending_post:new": {"id": "new"}, carousel.STAGE_KEY: {"new": {"mode": "photos"}}}
    assert carry_entries(state, [{"id": "old", "saved_draft_id": "d1"}], ["new"]) == []


# ─── a slide's alt through its redos, and a failed slide's Try again at its place ────
SLIDE = {"carousel_id": "deck", "slide": 2, "headline": "Feed it", "body": "Twice a day", "scene": "a jar of starter"}


class _Rows:
    """``db.query(...).filter(...)`` answering a post media's file name and copy source."""

    def __init__(self, media):
        self.media, self.wanted = media, None

    def query(self, *columns):
        return self

    def filter(self, *conditions):
        self.wanted = conditions[0].right.value
        return self

    def first(self):
        row = self.media.get(self.wanted)
        return SimpleNamespace(file_name=row[0], copied_from_id=row[1]) if row else None

    def scalar(self):
        row = self.media.get(self.wanted)
        return row[0] if row else None


def _slide_state(photo):
    return {
        carousel.SLIDES_KEY: {"g-slide": SLIDE},
        "chat_photos": [{"id": str(photo), "n": 3, "generated": True, "generation_id": "g-slide"}],
    }


class TestSlideAlt:
    def test_a_retry_of_a_failed_slide_is_that_slide(self):
        state = {carousel.SLIDES_KEY: {"g-failed": SLIDE}}
        assert carousel.slide_entry(None, state, "u", slide_of="g-failed") == SLIDE
        assert carousel.slide_alt(SLIDE) == "Feed it. Twice a day. a jar of starter."

    def test_a_redo_of_a_draft_copy_is_traced_to_its_slide(self):
        photo, media, copy = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        # The draft's image is a copy of the shadow's, which is named after the chat photo.
        db = _Rows({copy: ("photo.jpg", media), media: (f"chat-photo-3-{photo.hex[:12]}.jpg", None)})
        assert carousel.slide_entry(db, _slide_state(photo), "u", replace_media_id=copy) == SLIDE

    def test_an_image_that_is_no_slide_is_left_alone(self):
        media = uuid.uuid4()
        state = {carousel.SLIDES_KEY: {"g-slide": SLIDE}, "chat_photos": []}
        assert carousel.slide_entry(_Rows({media: ("upload.jpg", None)}), state, "u", replace_media_id=media) is None
        assert carousel.slide_entry(None, {}, "u", slide_of="g-x") is None

    def test_a_words_redo_draws_the_new_words_and_its_alt_names_them(self):
        """"Redo slide 2 with the headline 'Rise Slowly'" sent the edit model no words."""
        from app.agents.graph.pipeline import image_draw

        card = {"prompt": "Keep the slide's existing lettering style unchanged", "replace_media_id": "m2",
                "references": [{"kind": "post_media", "id": "m2"}], "slide_words": {"headline": "Rise  Slowly"}}
        redo = image_draw.as_slide_redo({}, SLIDE, card)
        assert 'replace its headline with exactly "Rise Slowly"' in redo["prompt"]
        assert 'keep its line "Twice a day" exactly as it is' in redo["prompt"]
        assert "Draw no other words" in redo["prompt"] and redo["references"] == card["references"]
        assert carousel.slide_alt({**SLIDE, **carousel.changed_words(card["slide_words"])}).startswith("Rise Slowly.")

    def test_a_look_redo_keeps_its_prompt(self):
        from app.agents.graph.pipeline import image_draw

        card = {"prompt": "warmer light", "references": [{"kind": "post_media", "id": "m2"}]}
        assert image_draw.as_slide_redo({}, SLIDE, card) is card

    def test_a_fresh_words_redo_is_drawn_as_the_deck_drew_it_from_the_cover(self):
        from app.agents.graph.pipeline import image_draw

        state = {
            carousel.SLIDES_KEY: {"g-cover": {**SLIDE, "slide": 1}, "g-cover2": {**SLIDE, "slide": 1}, "g-2": SLIDE},
            "chat_photos": [{"id": "p-cover", "generation_id": "g-cover"}, {"id": "p-cover2", "generation_id": "g-cover2"},
                            {"id": "p-2", "generation_id": "g-2"}],
        }
        entry = {**SLIDE, "style": "flat pastel", "aspect": "16:9"}
        redo = image_draw.as_slide_redo(state, entry, {"prompt": "x", "references": [], "slide_words": {"body": "Daily"}})
        assert redo["prompt"].startswith('Draw exactly these words and no others') and '"Daily"' in redo["prompt"]
        assert "Centre the lettering" in redo["prompt"]
        assert [r["id"] for r in redo["references"]] == ["p-cover2"]  # the cover as it stands (redone)

    def test_a_redo_that_changes_the_picture_names_the_new_scene_in_its_alt_and_lets_it_change(self, monkeypatch):
        """The edit planner's prompt drew a glass of water, the alt kept "a phone beside a mug",
        and the edit prompt asked both for the new picture and to keep the picture as it is."""
        from app.agents.graph.pipeline import create_place, edit_image, image_draw

        monkeypatch.setattr(edit_image, "image_target", lambda state, plan: {"id": "sp1"})
        monkeypatch.setattr(edit_image, "chat_photo_refs", lambda state, photos: ([], []))
        monkeypatch.setattr(edit_image.post_media, "media_of", lambda state, post_id, index: {"id": "m2"})
        monkeypatch.setattr(edit_image, "room_on", lambda state, post, replace_id: (replace_id, None, False))
        monkeypatch.setattr(edit_image, "with_replaced_base", lambda state, refs, post, mid: [{"kind": "post_media", "id": mid}])
        monkeypatch.setattr(create_place, "planned_aspect", lambda state, aspect: aspect)
        plan = SimpleNamespace(image_photos=[], image_replace_index=2, image_add=False, image_fresh=False,
                               image_prompt="Show a glass of water on a bedside table", image_aspect="4:5", image_model=None,
                               image_slide_headline="Drink Water First", image_slide_line="",
                               image_slide_scene="a glass of water on a bedside table")
        card, _ = edit_image.image_card({}, plan)
        assert card["slide_words"] == {"headline": "Drink Water First", "scene": "a glass of water on a bedside table"}

        redo = image_draw.as_slide_redo({}, SLIDE, card)
        assert "Change the picture behind the words to: a glass of water on a bedside table." in redo["prompt"]
        assert redo["prompt"].endswith("its layout, lettering style, palette — as it is.")
        alt = carousel.slide_alt({**SLIDE, **carousel.changed_words(card["slide_words"])})
        assert alt == "Drink Water First. Twice a day. a glass of water on a bedside table."

    def test_a_words_only_redo_keeps_its_picture(self):
        from app.agents.graph.pipeline import image_draw

        card = {"prompt": "Keep the picture as it is.", "references": [{"kind": "post_media", "id": "m2"}],
                "slide_words": {"headline": "Drink Water First"}}
        prompt = image_draw.as_slide_redo({}, SLIDE, card)["prompt"]
        assert "Change the picture" not in prompt and prompt.endswith("palette, picture — as it is.")


class TestSlideRedraw:
    STATE = {
        carousel.SLIDES_KEY: {"g-1": {"carousel_id": "deck", "slide": 1}, "g-2": SLIDE},
        "chat_photos": [{"id": "p-1", "generation_id": "g-1"}, {"id": "p-2", "generation_id": "g-2"}],
    }

    def test_a_followers_regenerate_starts_from_the_cover_only(self):
        refs = carousel.slide_references(self.STATE, SLIDE, [{"kind": "chat_photo", "id": "p-2"},
                                                             {"kind": "chat_photo", "id": "user-photo"}])
        assert refs == [{"kind": "chat_photo", "id": "p-1"}, {"kind": "chat_photo", "id": "user-photo"}]

    def test_the_covers_regenerate_takes_none_of_the_deck(self):
        cover = {"carousel_id": "deck", "slide": 1}
        assert carousel.slide_references(self.STATE, cover, [{"kind": "chat_photo", "id": "p-1"}]) == []

    def test_the_redraw_prompt_is_the_decks_from_the_words_as_they_stand(self):
        prompt = carousel.slide_redraw_prompt({**SLIDE, "headline": "Rise Slowly", "style": "flat"})
        assert '"Rise Slowly"' in prompt and "Match the first attached image" in prompt
        assert carousel.slide_redraw_prompt(SLIDE) is None  # drawn before the look was kept: its own prompt


class TestDeckShape:
    @pytest.mark.parametrize("network, shape", [("x", "16:9"), ("bluesky", "16:9"), ("instagram", "4:5"),
                                                ("threads", "4:5"), ("linkedin", "4:5"), (None, "4:5")])
    def test_x_and_bluesky_slides_are_wide(self, network, shape):
        from app.agents.graph.pipeline.carousel_draw import deck_aspect

        assert deck_aspect({}, network) == shape

    def test_a_shape_the_words_fixed_wins(self):
        from app.agents.graph.pipeline.carousel_draw import deck_aspect

        assert deck_aspect({"image_aspect": "1:1"}, "x") == "1:1"


def _draw_brief(platform="instagram"):
    return carousel.brief_section(SimpleNamespace(slide_mode="draw", plan=SimpleNamespace(slides=4),
                                                  content_platform=platform, slides_asked=None))


def test_the_users_slide_plan_wins_over_a_cover_and_a_call_to_action():
    """Four topics on four slides lost one to the cover."""
    brief = _draw_brief()
    assert "Where it fills all 4 slides, each slide is its own: no cover or call to action is added" in brief
    assert "Where it leaves slides free, slide 1 is the cover" in brief
    assert "- Slide 1 is the cover" not in brief and "The last slide is a call to action" not in brief


def test_a_caption_says_its_hashtags_are_the_exception_and_the_users_words_win():
    for media in ("draw", "photos"):
        norm = SimpleNamespace(slide_mode=media, plan=SimpleNamespace(slides=4), content_platform="instagram")
        caption = next(line for line in carousel.brief_section(norm).splitlines() if line.startswith("- `text`"))
        assert carousel.CAPTION_HASHTAGS in caption
    assert "exception" in carousel.CAPTION_HASHTAGS and "what the user or their instructions say" in carousel.CAPTION_HASHTAGS
    assert "hashtags at the end" not in _draw_brief("x")


def test_a_clamped_deck_tells_the_writer_every_count_is_the_clamped_one():
    norm = SimpleNamespace(slide_mode="draw", plan=SimpleNamespace(slides=4), content_platform="x", slides_asked=5)
    brief = carousel.brief_section(norm)
    assert "The user asked for 5 slides, but this post takes 4" in brief and "never 5" in brief
    assert "EXACTLY 4 slides" in brief
    unclamped = carousel.brief_section(SimpleNamespace(slide_mode="draw", plan=SimpleNamespace(slides=4),
                                                       content_platform="x", slides_asked=None))
    assert "The user asked for" not in unclamped

    def test_the_copy_on_the_post_takes_the_slide_alt_not_the_engine_description(self):
        from app.agents.shared.constants import IMAGE_ALTS_KEY
        from app.services.chat_attachments.attach import photo_alt

        photo = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
        state = {
            carousel.SLIDES_KEY: {"g-redo": SLIDE},
            IMAGE_ALTS_KEY: {"g-redo": "A glass jar on a wooden table"},
            "chat_photos": [{"id": str(photo.id), "n": 4, "generated": True, "generation_id": "g-redo", "prompt": "warmer"}],
        }
        assert photo_alt(state, photo, "instagram") == "Feed it. Twice a day. a jar of starter."
        state[carousel.SLIDES_KEY] = {}
        assert photo_alt(state, photo, "instagram") == "A glass jar on a wooden table"


def test_a_failed_slides_try_again_lands_at_its_place(monkeypatch):
    """Slide 2 of 4 failed; its Try again is drawn and attached last — then moved before slide 3."""
    from app.services import media as media_service
    from app.services.images import chat_turn

    s1, s3, s4, other, new = (uuid.uuid4() for _ in range(5))
    post_id, user = uuid.uuid4(), SimpleNamespace(id=uuid.uuid4())
    order = [s1, s3, s4, other, new]
    monkeypatch.setattr(media_service, "get_post_media", lambda db, pid: [SimpleNamespace(id=m) for m in order])
    moved = {}
    monkeypatch.setattr(media_service, "reorder_media", lambda db, uid, pid, ids: moved.update(post=pid, ids=ids))
    assert chat_turn.put_before(None, user, SimpleNamespace(id=new, post_id=post_id), str(s3)) is True
    assert moved == {"post": post_id, "ids": [s1, new, s3, s4, other]}
    # The next slide gone since: the image stays last.
    moved.clear()
    assert chat_turn.put_before(None, user, SimpleNamespace(id=new, post_id=post_id), str(uuid.uuid4())) is False
    assert moved == {}


def test_before_goes_with_a_new_image_for_a_post_only():
    from pydantic import ValidationError

    from app.schemas.session import ImageTurnRequest

    base = {"prompt": "p", "model": "m", "aspect": "4:5", "idempotency_key": str(uuid.uuid4())}
    ok = ImageTurnRequest(**base, target={"kind": "post", "post_id": "p1"}, before_media_id=str(uuid.uuid4()))
    assert ok.before_media_id is not None
    with pytest.raises(ValidationError):
        ImageTurnRequest(**base, target={"kind": "chat"}, before_media_id=str(uuid.uuid4()))
    with pytest.raises(ValidationError):
        ImageTurnRequest(**base, target={"kind": "post", "post_id": "p1"}, before_media_id=str(uuid.uuid4()),
                         replace_media_id=str(uuid.uuid4()))


def test_the_strip_reads_each_slide_as_it_stands_on_its_post(monkeypatch):
    """Slide 2 redone since: its card reads the redo's image there and its place on the post."""
    from app.services.sessions import image_offers

    m1, m2_old, m2_new = (str(uuid.uuid4()) for _ in range(3))
    state = {carousel.SLIDES_KEY: {"g1": {"carousel_id": "d", "slide": 1}, "g2": {"carousel_id": "d", "slide": 2},
                                   "g2b": {"carousel_id": "d", "slide": 2}}}
    cards = [{"generation": {"id": g}, "carousel_id": "d", "slide": n, "carousel_post_id": "sp"} for g, n in (("g1", 1), ("g2", 2))]

    def read(media, photo):
        return {"placements": [{"session_post_id": "sp", "media_id": media}] if media else [], "chat_photo_id": photo,
                "photo_n": 1, "generation": {"image_url": f"https://cdn/{photo}"}}

    reads = {"image:g1": read(m1, "p1"), "image:g2": read(None, "p2"), "image:g2b": read(m2_new, "p2b")}

    class _Db:
        def query(self, *a):
            return self

        def filter(self, *a):
            return self

        def all(self):
            return [(uuid.UUID(m1), 0), (uuid.UUID(m2_new), 1)]

        def close(self):
            pass

    monkeypatch.setattr("app.database.SessionLocal", _Db)
    now = image_offers._slides_now(state, cards, reads)
    assert now["g1"] == {"media_id": m1, "position": 0, "chat_photo_id": "p1", "photo_n": 1, "image_url": "https://cdn/p1"}
    assert now["g2"]["media_id"] == m2_new and now["g2"]["position"] == 1 and now["g2"]["chat_photo_id"] == "p2b"
    assert m2_old not in str(now)


def test_the_agents_pictures_reach_the_writers_scenes_and_look():
    """The agent's three documentary prompts with no children went nowhere and the
    writer drew paper-cut slides with children; a drawn deck's pictures are the writer's to follow."""
    prompts = ["Documentary photo of sketches on a table, no children visible.",
               "Documentary close-up of adult hands at work, no faces or children.", "A finished project, no children."]
    plan = SimpleNamespace(slides=3, media_request="generate", image_prompts=prompts, image_prompt=prompts[0])
    brief = carousel.brief_section(SimpleNamespace(slide_mode="draw", plan=plan, content_platform="instagram",
                                                   slides_asked=None))
    assert "each slide in order" in brief and "a photo stays a photo" in brief
    assert all(p in brief for p in prompts) and "<pictures>" in brief
    one = SimpleNamespace(slides=3, media_request="generate", image_prompts=[], image_prompt="Watercolour fox.")
    assert "every slide" in carousel.brief_section(SimpleNamespace(slide_mode="draw", plan=one,
                                                                   content_platform="instagram", slides_asked=None))
    assert "<pictures>" not in _draw_brief()  # no picture asked: the writer picks the look as before

"""A post written from a fetched link is checked against its source once (grounding.py).

The check is one structured model call per segment (stubbed here: no test calls a model);
these prove what code does with its answers — the checker never writes post text, a claim is
kept only when its quote is in its segment, kept claims reach the writer once as retry feedback, no
second check, no call without a source, and the post kept as written when a call fails.
"""

import pytest

from app.agents import model_config
from app.agents.graph.pipeline import grounding
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.services import llm as llm_module
from tests.support.fakes.graph import FakeCtx

WRITER_SLUG = "sonnet"
SOURCE = "Apollo 11 landed on July 20, 1969. Armstrong took manual control. The landing site was long."


@pytest.fixture(autouse=True)
def _pinned_model_config(monkeypatch):
    model_config.reset_model_configs()
    monkeypatch.setattr(model_config, "_model_configs",
                        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


class _Client:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    async def complete(self, prompt, **kw):
        self.calls.append({"prompt": prompt, **kw})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def client(monkeypatch):
    holder = {}

    def install(*answers):
        holder["c"] = _Client(answers)
        monkeypatch.setattr(llm_module, "get_llm_client", lambda: holder["c"])
        return holder["c"]

    return install


def _state(**extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "post_type": {"name": "Post", "slug": "post"},
             "_parsed_content": SOURCE, "_parsed_url": "https://www.nasa.gov/mission/apollo-11/",
             "_turn_message": "3 posts from this link https://www.nasa.gov/mission/apollo-11/"}
    state.update(extra)
    return state


def _norm(state, **plan):
    return normalize_plan(state, PostPlan(brief="Apollo 11", sub_mode=plan.pop("sub_mode", "FROM_LINK"), **plan))


def _pending(state):
    return [v for k, v in state.items() if k.startswith("_pending_post:")]


def _answer(claims=(), links=()):
    return {"links": list(links), "other_unsupported": [{"quote": c, "why": "not in the source"} for c in claims]}


def _link(quote, stated, source_words=""):
    return {"quote": quote, "kind": "purpose", "source_words": source_words, "stated": stated}


async def test_claims_go_to_the_writer_once_and_its_rewrite_is_saved_unchecked(client, caplog):
    caplog.set_level("INFO", logger=grounding.__name__)
    state = _state()
    c = client(_answer(links=[_link("because he flew by hand", False)]))
    ctx = FakeCtx(state, responses=[
        '{"text": "Apollo 11 landed long because he flew by hand.", "parts": null}',
        '{"text": "Apollo 11 landed long. Armstrong took manual control.", "parts": null}',
    ])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)

    assert result["success"] is True
    assert len(ctx.run_calls) == 2 and len(c.calls) == 1
    assert _pending(state)[0]["post"] == "Apollo 11 landed long. Armstrong took manual control."
    call = c.calls[0]
    assert call["model"] == grounding.GROUNDING_MODEL and call["purpose"] == "post_grounding"
    assert SOURCE in call["system"] and "because he flew by hand" in call["prompt"]
    assert "because he flew by hand" not in call["system"] and SOURCE not in call["prompt"]
    assert call["cache_system"] is False  # one segment: nothing reads a cache write
    retry_brief = str(ctx.run_calls[1]["node_input"])
    assert '"because he flew by hand" — the source does not state this purpose link' in retry_brief
    assert "Apollo 11 landed long because he flew by hand." in retry_brief  # the attempt it rejects
    assert "[GROUND] post 0: segments=1 claims=1 dropped=0 failed=0" in caplog.text


async def test_a_rewrite_that_breaks_the_posts_checks_is_retried_by_the_writer(client):
    state = _state()
    state["_turn_message"] += ", under 60 characters"
    norm = _norm(state, user_char_limit=60, char_limit_quote="under 60 characters", length_counts="post_characters")
    c = client(_answer(["the one correction"]))
    ctx = FakeCtx(state, responses=[
        '{"text": "Armstrong made the one correction.", "parts": null}',
        '{"text": "' + "x" * 90 + '", "parts": null}',  # the rewrite runs past the cap: rejected as usual
        '{"text": "Armstrong took manual control.", "parts": null}',
    ])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)

    assert result["success"] is True
    assert len(ctx.run_calls) == 3 and len(c.calls) == 1
    assert _pending(state)[0]["post"] == "Armstrong took manual control."


async def test_no_claims_keeps_the_post(client):
    state = _state()
    c = client(_answer())
    ctx = FakeCtx(state, responses=['{"text": "Apollo 11 landed on July 20, 1969.", "parts": null}'])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)

    assert result["success"] is True and len(c.calls) == 1 and len(ctx.run_calls) == 1
    assert _pending(state)[0]["post"] == "Apollo 11 landed on July 20, 1969."


async def test_a_claim_whose_quote_is_not_in_the_post_is_dropped(client, caplog):
    caplog.set_level("INFO", logger=grounding.__name__)
    state = _state()
    # The model quotes words the post never wrote (paraphrased, or from the source): no claim, no rewrite.
    c = client(_answer(["he steered around a crater"], links=[_link("Armstrong dodged it by hand", False)]))
    ctx = FakeCtx(state, responses=['{"text": "Apollo 11 landed long. Armstrong took manual control.", '
                                    '"parts": null}'])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)

    assert result["success"] is True and len(c.calls) == 1 and len(ctx.run_calls) == 1
    assert _pending(state)[0]["post"] == "Apollo 11 landed long. Armstrong took manual control."
    assert "claims=0 dropped=2" in caplog.text


def test_a_quote_matches_across_case_quote_marks_spacing_and_end_punctuation():
    seg = grounding.Segment("text", 0, "Armstrong\u2019s  hand\nflew it \u2014 to dodge a crater.")
    assert grounding._quoted(seg, "armstrong's hand flew it - to dodge a crater")
    assert grounding._quoted(seg, '"to dodge a crater."')
    assert not grounding._quoted(seg, "to avoid a crater")
    assert not grounding._quoted(seg, "  ")


async def test_a_failed_check_keeps_the_post_as_written(client, caplog):
    state = _state()
    client(TimeoutError("late"))
    ctx = FakeCtx(state, responses=['{"text": "Apollo 11 landed long because he flew by hand.", "parts": null}'])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)

    assert result["success"] is True and len(ctx.run_calls) == 1
    assert _pending(state)[0]["post"] == "Apollo 11 landed long because he flew by hand."
    assert "failed=1" in caplog.text and "TimeoutError" in caplog.text


@pytest.mark.parametrize("sub_mode,content", [("CREATE", SOURCE), ("FROM_LINK", "")])
async def test_no_source_text_no_call(client, sub_mode, content):
    state = _state(_parsed_content=content)
    c = client()
    ctx = FakeCtx(state, responses=['{"text": "A post about Apollo 11.", "parts": null}'])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state, sub_mode=sub_mode), 0)

    assert result["success"] is True and c.calls == []


def test_a_link_is_supported_only_when_the_source_ties_it():
    seg = grounding.Segment("text", 0, "He flew by hand to dodge a crater. He flew past a crater by hand. "
                                       "Maneuvers to avoid a crater added 40 s. It was the one correction.")
    answer = {"links": [
        _link("flew by hand to dodge a crater", False),
        _link("flew past a crater by hand", True),  # marked stated, but no source words quoted
        _link("Maneuvers to avoid a crater added 40 s", True, "due to translation maneuvers to avoid a crater"),
    ], "other_unsupported": [{"quote": "the one correction", "why": "the source gives no count"}]}
    claims, dropped = grounding._claims(seg, answer)
    assert [c.quote for c in claims] == ["flew by hand to dodge a crater", "flew past a crater by hand",
                                         "the one correction"]
    assert dropped == 0 and claims[0].why == "the source does not state this purpose link"


async def test_every_thread_part_is_checked_and_claims_keep_their_part(client):
    parts = ["650 million watched. Here's the story.", "It launched July 16.",
             "Armstrong flew by hand to dodge a crater.", "They splashed down July 24."]
    out = WriterOutput(text="", parts=parts)
    # One answer per segment; a claim quoting another part's words is dropped where it was reported.
    c = client(_answer(), _answer(["Armstrong flew by hand"]),
               _answer(links=[_link("flew by hand to dodge a crater", False)]), _answer())

    claims = await grounding.check_post(SOURCE, out, parts, 0)

    assert len(c.calls) == 4
    for call, part in zip(c.calls, parts):
        assert call["prompt"].endswith(f"<segment>\n{part}\n</segment>")
        assert all(p in call["prompt"] for p in parts)  # the whole post as context
        # The cached prefix: the rules and the source alone, the same for every segment.
        assert call["system"] == c.calls[0]["system"] and call["cache_system"] is True
        assert SOURCE in call["system"] and not any(p in call["system"] for p in parts)
        assert SOURCE not in call["prompt"] and "Step 1" not in call["prompt"]
    assert [(cl.segment.name, cl.quote) for cl in claims] == [("Part 3", "flew by hand to dodge a crater")]
    text = grounding.feedback(claims)
    assert text.startswith("These claims") and 'Part 3: "flew by hand to dodge a crater"' in text
    assert "[Segment" not in text


async def test_the_first_check_is_answered_before_the_rest_run_at_once(monkeypatch):
    import asyncio

    started, finished, release = [], [], asyncio.Event()

    class _Slow:
        async def complete(self, prompt, **kw):
            started.append(prompt)
            if len(started) == 1:
                await asyncio.sleep(0.01)
                assert len(started) == 1  # alone until it answered: it writes the cache the rest read
            else:
                assert len(finished) >= 1
                if len(started) == 3:
                    release.set()
                await asyncio.wait_for(release.wait(), 2)  # only both in flight at once release
            finished.append(prompt)
            return _answer()

    monkeypatch.setattr(llm_module, "get_llm_client", lambda: _Slow())
    out = WriterOutput(text="", parts=["A.", "B."], title="T")
    assert await grounding.check_post(SOURCE, out, out.parts, 0) == []
    assert len(started) == len(finished) == 3


async def test_a_failed_first_check_leaves_the_rest_checked(client, caplog):
    out = WriterOutput(text="", parts=["It launched July 16.", "Armstrong made the one correction."])
    c = client(TimeoutError("late"), _answer(["the one correction"]))
    claims = await grounding.check_post(SOURCE, out, out.parts, 0)
    assert len(c.calls) == 2 and [(cl.segment.name, cl.quote) for cl in claims] == [("Part 2", "the one correction")]
    assert "failed=1" in caplog.text and "Part 1: TimeoutError" in caplog.text


async def test_sibling_posts_of_one_source_share_the_cached_prefix(client):
    one, two = WriterOutput(text="One.", title="T1"), WriterOutput(text="Two.", title="T2")
    c = client(_answer(), _answer(), _answer(), _answer())
    await grounding.check_post(SOURCE, one, None, 0)
    await grounding.check_post(SOURCE, two, None, 1)
    assert len({call["system"] for call in c.calls}) == 1 and len({call["prompt"] for call in c.calls}) == 4


def test_every_segment_a_reader_sees_is_one_segment():
    out = WriterOutput(text="Caption.", title="Flew past a crater by hand",
                       link_reply="Read more\nhttps://www.nasa.gov/x",
                       slides=[{"headline": "Eagle landed", "body": "Flew by hand to dodge it", "scene": "moon"},
                               {"headline": "Home", "body": "", "scene": "sea"},
                               {"headline": "", "body": "", "scene": "sky"}])
    segs = grounding.segments(out, None)
    assert [(s.name, s.text) for s in segs] == [
        ("The post", "Caption."), ("The title", "Flew past a crater by hand"),
        ("The link reply", "Read more\nhttps://www.nasa.gov/x"),
        ("Slide 1", "Eagle landed\nFlew by hand to dodge it"), ("Slide 2", "Home")]


async def test_a_saved_thread_carries_no_checker_framing(client):
    state = _state(_turn_message="a 2-part thread from this link https://www.nasa.gov/mission/apollo-11/")
    norm = _norm(state, is_thread=True, thread_parts=2)
    c = client(_answer(), _answer(links=[_link("because Armstrong flew by hand", False)]))
    ctx = FakeCtx(state, responses=[
        '{"text": "", "parts": ["Apollo 11 landed on July 20, 1969.", "It landed long because Armstrong flew by hand."]}',
        '{"text": "", "parts": ["Apollo 11 landed on July 20, 1969.", "Armstrong took manual control. It landed long."]}',
    ])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)

    assert result["success"] is True and len(c.calls) == 2 and len(ctx.run_calls) == 2
    saved = _pending(state)[0]
    assert saved["parts"] == ["Apollo 11 landed on July 20, 1969.", "Armstrong took manual control. It landed long."]
    assert not any("[" in p for p in saved["parts"])
    retry_brief = str(ctx.run_calls[1]["node_input"])
    assert 'Part 2: "because Armstrong flew by hand"' in retry_brief and "[Part 2] It landed long" in retry_brief


async def test_a_carousel_checks_each_slide_and_the_writer_rewrites_them(client):
    from app.agents.graph.pipeline import carousel

    ask = "a 2-slide Instagram carousel from this link https://www.nasa.gov/mission/apollo-11/"
    state = _state(_turn_message=ask, social_connection_platform="instagram",
                   **{carousel.SENT_MESSAGE_KEY: ask})
    norm = _norm(state, slides=2, slides_quote="2-slide Instagram carousel", slide_media="draw")
    assert norm.slide_mode == "draw"
    c = client(_answer(), _answer(links=[_link("to dodge a crater", False)]), _answer())
    ctx = FakeCtx(state, responses=[
        '{"text": "Apollo 11.", "parts": null, "slide_style": "film", "slides": ['
        '{"headline": "Landed", "body": "Flew by hand to dodge a crater", "scene": "moon"}, '
        '{"headline": "Home", "body": "", "scene": "sea"}]}',
        '{"text": "Apollo 11.", "parts": null, "slide_style": "film", "slides": ['
        '{"headline": "Landed", "body": "Partly flown by hand", "scene": "moon"}, '
        '{"headline": "Home", "body": "", "scene": "sea"}]}'])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)

    assert result["success"] is True and len(ctx.run_calls) == 2 and len(c.calls) == 3
    assert 'Slide 1: "to dodge a crater"' in str(ctx.run_calls[1]["node_input"])
    slides = carousel.staged(state, result["post_id"])["slides"]
    assert [s["body"] for s in slides] == ["Partly flown by hand", ""]


async def test_the_brief_carries_the_same_source_the_check_reads():
    state = _state()
    assert grounding.link_source(state, _norm(state).plan) == SOURCE
    assert grounding.link_source(state, _norm(state, sub_mode="CREATE").plan) == ""


async def test_a_duplicate_re_roll_keeps_the_claims_rejection(client):
    """A link post's rewrite is not checked again, so a duplicate re-roll after a claims rejection carries
    that rejection too: without it the re-roll brought the rejected claim back."""
    from app.agents.graph.pipeline.post_runs import BatchGuard

    state = _state()
    c = client(_answer(links=[_link("because he flew by hand", False)]))
    guard = BatchGuard(semantic=False)
    guard.accepted.append("Apollo 11 landed long. Armstrong took manual control.")
    ctx = FakeCtx(state, responses=[
        '{"text": "Apollo 11 landed long because he flew by hand.", "parts": null}',
        '{"text": "Apollo 11 landed long. Armstrong took manual control.", "parts": null}',  # a sibling's
        '{"text": "On July 20, 1969 Apollo 11 touched down past its planned site.", "parts": null}',
    ])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0, guard)

    assert result["success"] is True
    assert len(ctx.run_calls) == 3 and len(c.calls) == 1
    reroll_brief = str(ctx.run_calls[2]["node_input"])
    assert '"because he flew by hand" — the source does not state this purpose link' in reroll_brief

"""tester3 round and the live proofs of points 2-8.

9. "A post for each photo": each post's text described all three photos — each writer reads
   only the photo its post carries.
11. Writers on reasoning models ran at their row's "medium" (Grok: 60 s, 5,613 reasoning
    tokens for a 208-char post) — a writer's effort is capped at low.
12. One request made three posts with no count asked — one post is the default, several
    written as options are said to be options.
Thread edits (live proof of point 3): a model-copied post id one group off failed every op
after it; a merged part the planner could not bring under the cap is shortened by one call.

No test calls a model.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.agents import model_config
from app.agents.graph.pipeline import photo_notes
from app.agents.graph.pipeline.briefs import _own_photo
from app.agents.graph.pipeline.edit_post_ids import snap_thread_post_ids
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY, remember_created
from app.agents.graph.pipeline.planner import DEFAULT_COUNT, normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.thread_caps import Violation
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.graph.pipeline.turn_headline import create_headline
from tests.test_graph_model_config import extra_body, seed_model_configs

POST_ID = "00000104-0000-4000-8000-000000000104"


def _photo_state(numbers=(1, 2, 3)) -> dict:
    return {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [],
        "chat_photos": [{"n": n, "id": f"id-{n}", "url": f"https://cdn/{n}.png", "mime": "image/png",
                         "r2_key": f"u/{n}.png"} for n in numbers],
        "_turn_meta": {"photos": [f"id-{n}" for n in numbers]},
        "_chat_photo_notes": {f"id-{n}": {"summary": f"a mug ({n})", "failed": False} for n in numbers},
    }


# --- 9. each photo's writer reads its own photo -----------------------------------------------


def test_each_photo_writer_reads_only_the_photo_its_post_carries():
    state = _photo_state()
    plan = PostPlan(brief="a post for each photo", photos_one_each=True)

    assert [_own_photo(state, plan, i) for i in range(4)] == ["id-1", "id-2", "id-3", None]
    assert _own_photo(state, PostPlan(brief="one post", photos=[1, 2]), 0) is None  # all on one post

    block = photo_notes.photos_block(state, described={"id-2"}, one_post=True)
    assert "a mug (2)" in block
    assert "a mug (1)" not in block and "a mug (3)" not in block
    assert "on another post, not this one" in block


def test_a_post_for_each_photo_with_no_number_writes_one_per_photo():
    state = _photo_state()
    assert normalize_plan(state, PostPlan(brief="each", photos_one_each=True)).total_posts == 3
    assert normalize_plan(state, PostPlan(brief="each", photos_one_each=True, photos=[1, 3])).total_posts == 2


# --- 11. a writer's reasoning effort --------------------------------------------------------


def test_a_writers_effort_is_capped_at_low_on_every_reasoning_row(monkeypatch):
    seed_model_configs(monkeypatch, {
        "grok": ("x-ai", "grok-4.7", "medium"), "chatgpt": ("openai", "gpt-6.2-sol", "medium"),
        "fast": ("x-ai", "grok-fast"), "plain": ("openai", "gpt-x", "none"),
    })
    cap = model_config.WRITER_EFFORT_CAP

    assert extra_body(model_config.get_model_for_agent("grok", effort_cap=cap)) == {"reasoning": {"effort": "low"}}
    assert extra_body(model_config.get_model_for_agent("chatgpt", effort_cap=cap)) == {"reasoning": {"effort": "low"}}
    # A lower effort stays as it is; no cap leaves the row's own.
    assert extra_body(model_config.get_model_for_agent("fast", effort_cap=cap)) == {"reasoning": {"effort": "minimal"}}
    assert extra_body(model_config.get_model_for_agent("plain", effort_cap=cap)) == {"reasoning": {"effort": "none"}}
    assert extra_body(model_config.get_model_for_agent("grok")) == {"reasoning": {"effort": "medium"}}
    assert model_config.capped_effort("max", "low") == "low"
    assert model_config.capped_effort(None, "low") is None


# --- 12. one post by default; options said ---------------------------------------------------


def test_one_post_unless_a_count_is_asked():
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "_turn_message": "write smth about burnout"}
    assert DEFAULT_COUNT == 1
    assert normalize_plan(state, PostPlan(brief="burnout")).total_posts == 1


def _created_state(ids, *, options):
    state = {"posts": [{"id": pid, "post": pid} for pid in ids], "_turn_message": "posts about tea"}
    remember_created(state, ids, len(ids), options=options)
    return state


def test_several_posts_written_as_options_are_said_to_be_options():
    assert create_headline(_created_state(["a", "b", "c"], options=True), {}) == \
        "Wrote 3 options to choose from: posts 1–3."
    assert create_headline(_created_state(["a", "b", "c"], options=False), {}) == "Wrote posts 1–3."
    one = _created_state(["a"], options=True)
    assert one[PENDING_CREATED_KEY]["options"] is False
    assert create_headline(one, {}) == "Wrote post 1."


# --- thread edits (point 3's live proof) -----------------------------------------------------


def _thread_state(*ids):
    return {"posts": [{"id": pid, "post": "a", "parts": ["a", "b", "c"], "is_thread": True} for pid in ids]}


def test_a_thread_op_whose_post_id_is_one_group_off_takes_the_boards_id():
    bad = "00000104-0000-4000-80d900-000000000104"  # a group copied with two characters too many
    plan = ThreadEditPlan(operations=[
        ThreadOperation(action="edit", post_id=POST_ID, index=1, content="x"),
        ThreadOperation(action="remove", post_id=bad, index=3),
    ])

    snapped = snap_thread_post_ids(_thread_state(POST_ID), plan)
    assert [op.post_id for op in snapped.operations] == [POST_ID, POST_ID]

    other = "11111111-2222-3333-4444-555555555555"
    near = snap_thread_post_ids(_thread_state(POST_ID, other), plan)
    assert near.operations[1].post_id == POST_ID  # the one id a few characters away
    far = ThreadEditPlan(operations=[ThreadOperation(action="remove", post_id="z" * 36, index=3)])
    assert snap_thread_post_ids(_thread_state(POST_ID, other), far).operations[0].post_id == "z" * 36


def _violation(text: str, *, written: bool = True) -> Violation:
    return Violation(POST_ID, 2, len(text), 40, False, None, None, text, written)


def test_a_part_the_plan_wrote_over_its_cap_is_shortened_by_one_call(monkeypatch):
    long_text = "Lots of people having pets does not mean they will join a pet network."
    calls = []

    class Client:
        async def complete_result(self, prompt, **kwargs):
            calls.append(kwargs["purpose"])
            return SimpleNamespace(text="Pet owners won't all join a pet network.")

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Client())
    from app.agents.graph.pipeline.thread_shorten import shortened_plan

    plan = ThreadEditPlan(operations=[
        ThreadOperation(action="edit", post_id=POST_ID, index=2, content=long_text),
        ThreadOperation(action="remove", post_id=POST_ID, index=3),
    ])
    state = _thread_state(POST_ID)

    shorter = asyncio.run(shortened_plan(state, plan, [_violation(long_text)]))
    assert shorter.operations[0].content == "Pet owners won't all join a pet network."
    assert shorter.operations[1].action == "remove"
    assert calls == ["thread_part_shorten"]
    # A part the plan left as it stands is never rewritten here.
    assert asyncio.run(shortened_plan(state, plan, [_violation(long_text, written=False)])) is None


# ---: "write 3 posts, and schedule post 1" placed all three ---------------------------


def test_a_create_placement_takes_only_the_posts_the_user_named():
    from app.agents.graph.pipeline.create_place import named_for_placement

    state = {"posts": [], "_turn_message": "Write 3 posts, and schedule post 1 for Thursday at 9:00"}
    posts = [{"id": pid, "post": pid} for pid in ("a", "b", "c")]
    remember_created(state, ["a", "b", "c"], 3)
    for post in posts:
        state[f"_pending_post:{post['id']}"] = post

    def named(numbers, quote):
        fields = {"placement_posts": numbers, "placement_posts_quote": quote}
        return [p["id"] for p in named_for_placement(state, posts, fields)]

    assert named([1], "post 1") == ["a"]
    assert named([], "") == ["a", "b", "c"]  # every new post, as before
    assert named([2], "post 1") == ["a", "b", "c"]  # a number its quote does not carry
    assert named([1], "post one") == ["a", "b", "c"]  # words not in this turn's message


# ---: "1,000 characters" on a post its network caps lower was charged --------------


def test_a_length_the_network_cannot_take_is_refused_before_any_writer():
    from app.agents.graph.pipeline.length_cap import unreachable_length

    def state(text):
        return {"social_connection_platform": "bluesky",
                "posts": [{"id": "p1", "post": text, "parts": None, "content_platform": "bluesky"}]}

    full = state("x" * 290)
    refusal = unreachable_length(full, 1000, ["p1"])
    assert refusal == ("Bluesky allows 300 characters per post, and post 1 is already 290, so it can't be "
                       "made 1,000 characters long there. Nothing was changed.")
    assert unreachable_length(state("x" * 150), 1000, ["p1"]) is None  # room to grow: lengthened to the cap
    assert unreachable_length(full, 250, ["p1"]) is None  # within the cap
    assert unreachable_length(full, None, ["p1"]) is None


def test_a_length_for_another_networks_version_is_not_refused_on_the_main_text():
    """"make the LinkedIn version 1,000 characters" on an X+LinkedIn post whose
    X text is 270 was refused on X's 280 — the op edits the LinkedIn version, under its own limit."""
    from types import SimpleNamespace

    from app.agents.graph.pipeline.length_cap import unreachable_length

    state = {"social_connection_platform": "x",
             "posts": [{"id": "p1", "post": "x" * 270, "parts": None, "content_platform": "x"}]}

    assert unreachable_length(state, 1000, [SimpleNamespace(post_id="p1", network="LinkedIn")]) is None
    assert unreachable_length(state, 1000, [SimpleNamespace(post_id="p1", network="x")])  # the main text: refused
    assert unreachable_length(state, 1000, [SimpleNamespace(post_id="p1", network=None)])


def test_a_turn_aimed_at_linkedin_is_not_refused_on_the_free_x_main_text():
    """destination and op both LinkedIn on a free-X + LinkedIn card — the
    bypass did not run and X's 280 refused "make the LinkedIn version 1,000 characters"."""
    from types import SimpleNamespace

    from app.agents.graph.pipeline import length_cap

    post = {"id": "p1", "post": "x" * 270, "parts": None, "content_platform": "x"}
    aimed = {"social_connection_platform": "x", "_turn_destination_platform": "linkedin", "posts": [post]}

    assert length_cap.unreachable_length(aimed, 1000, [SimpleNamespace(post_id="p1", network="linkedin")]) is None
    assert length_cap.unreachable_length(aimed, 1000, [SimpleNamespace(post_id="p1", network=None)]) is None
    assert not length_cap.on_main_version(aimed, post, ["linkedin"])  # edits.py's cap note skips it too
    unreachable_length = length_cap.unreachable_length
    on_x = {**aimed, "_turn_destination_platform": "x"}
    assert unreachable_length(on_x, 1000, [SimpleNamespace(post_id="p1", network=None)])  # the main text: refused


# --- QA s2: a short post's LinkedIn version ballooned to ~1,300 characters ------------------


def test_a_short_posts_linkedin_version_stays_short():
    from app.agents.graph.pipeline.versions import Profile, Target, _length_cap, version_brief

    def target(text):
        return Target(profile=Profile("linkedin", 3000), account_ids=["li"], handle=None, context={},
                      thread_ok=False, base_parts=[text])

    short = target("x" * 103)
    assert _length_cap(short) == 253
    brief = version_brief(short, "x", "")
    assert "At most 253 characters" in brief and "600 to 1,300" not in brief
    assert _length_cap(target("x" * 500)) is None  # a post with substance: LinkedIn's fuller note
    assert "fuller post" in version_brief(target("x" * 500), "x", "")
    assert _length_cap(Target(profile=Profile("bluesky", 300), account_ids=["b"], handle=None, context={},
                              thread_ok=False, base_parts=["x" * 103])) is None

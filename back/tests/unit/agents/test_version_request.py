"""Every per-network version keeps what the creator asked of this post.

A chat with Instagram main and a Facebook Page asked for a post starting with a fixed
tag: the shared post kept it, the Facebook version dropped it — its brief held the
post, the network's rules and the account's style, never the turn's request. Now the
version brief (and the neutral-base brief) carries the request as the main
writer read it: the planner's brief, a Recreate's own ask, an edit's message. Which
words it asks for is the model's read. The writer seam is canned: no
test calls a model.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.agents.graph.pipeline import versions
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.pipeline.versions import Profile, Target, build_versions, turn_request, version_brief
from app.services.sessions.accounts import CONTEXTS_KEY
from tests.support.fakes.graph import FakeCtx

ASK = "A short post about our spring sale. Start the text with [SALE]."
HEADING = "## What the creator asked for this post — keep it in this version"
IG, FB, LI = "ig-1", "fb-1", "li-1"
ACCOUNTS = [(IG, "instagram", {}), (FB, "facebook", {"username": "page", "text_limit": 300}),
            (LI, "linkedin", {"username": "me", "text_limit": 300, "thread_state": "unsupported"})]
POST = {"post": "[SALE] Spring sale: 20% off everything this week.", "parts": None}


def _target(platform: str = "facebook", thread_ok: bool = True, parts=None) -> Target:
    return Target(Profile(platform, 300), [f"{platform}-1"], "page", {}, thread_ok, parts or [POST["post"]])


class Writer:
    def __init__(self, shortfall: str = ""):
        self.briefs: list[tuple[str, str]] = []
        self.shortfall = shortfall

    async def __call__(self, brief, run_id, target):
        self.briefs.append((run_id, brief))
        if run_id.endswith("-base"):
            return WriterOutput(text=POST["post"])
        return WriterOutput(text=f"[SALE] {target.profile.platform} take.", shortfall=self.shortfall)


def test_the_version_brief_carries_the_turns_request_to_keep():
    brief = version_brief(_target(), "instagram", "", request=ASK)
    assert HEADING in brief and ASK in brief
    assert "a fixed opening or ending" in brief and "The number of posts" in brief
    # The network's own rules and the shape rule still stand beside it.
    assert "## Facebook rules" in brief and "at most 300 characters" in brief


def test_no_request_leaves_the_brief_as_it_was():
    assert version_brief(_target(), "instagram", "", request="  ") == version_brief(_target(), "instagram", "")
    assert HEADING not in version_brief(_target(), "instagram", "")


def test_a_network_with_no_threads_keeps_its_one_post_rule_with_a_request():
    brief = version_brief(_target("linkedin", thread_ok=False, parts=["One.", "Two."]), "x", "", request=ASK)
    assert "One post only: this account cannot post a thread" in brief and ASK in brief


async def test_every_version_and_the_neutral_base_read_the_request():
    writer = Writer()
    outcome = await build_versions(POST, ACCOUNTS, write=writer, request=ASK,
                                   instructions=lambda _id, _ctx: "", base_instructions="End with BANANA.", per_network=True)
    base = [b for run_id, b in writer.briefs if run_id.endswith("-base")]
    adapted = [b for run_id, b in writer.briefs if not run_id.endswith("-base")]
    assert len(base) == 1 and ASK in base[0] and "End with BANANA." in base[0]  # A4i still runs
    assert len(adapted) == 2 and all(ASK in b and HEADING in b for b in adapted)
    assert outcome.settings[FB]["parts_override"] == ["[SALE] facebook take."]
    assert outcome.notes == []


async def test_the_writers_shortfall_never_becomes_a_version_note():
    # A local walk: asked to fill it, the adapter wrote noise on 2 of 2 versions.
    outcome = await build_versions(POST, ACCOUNTS[:2], write=Writer(shortfall="Facebook can't be two posts."),
                                   request=ASK)
    assert outcome.notes == []


def test_turn_request_is_what_the_main_writer_read():
    plan = SimpleNamespace(brief=ASK)
    assert turn_request(SimpleNamespace(plan=plan, recreate_source_text=None)) == ASK
    recreate = SimpleNamespace(plan=plan, recreate_source_text="Old post.", recreate_request="end with #spring")
    assert turn_request(recreate) == "end with #spring"
    button = SimpleNamespace(plan=plan, recreate_source_text="Old post.", recreate_request=None)
    assert turn_request(button) == ""
    assert turn_request(None) == ""


async def test_the_create_hook_passes_the_planners_brief(monkeypatch):
    seen: list[str] = []

    async def fake_attempt(ctx, slug, brief, run_id, *, brief_only=False):
        seen.append(brief)
        return WriterOutput(text="[SALE] Page take.")

    monkeypatch.setattr(versions, "run_writer_attempt", fake_attempt)
    state = {
        "social_connection_id": IG, "social_connection_platform": "instagram", "_social_connection_data": {},
        "social_connection_ids": [IG, FB], CONTEXTS_KEY: {FB: {"platform": "facebook", "username": "page"}},
        "_pending_post:p1": {"id": "p1", **POST},
    }
    ctx = FakeCtx(state=state)
    norm = SimpleNamespace(keep_wording=False, plan=SimpleNamespace(brief=ASK, per_network=True), recreate_source_text=None)
    await versions.add_network_versions(ctx, "sonnet", norm, {"success": True, "post_id": "p1"}, style=None)
    assert seen and all(ASK in b for b in seen)
    assert ctx.state["_pending_post:p1"]["per_connection_settings"][FB]["parts_override"] == ["[SALE] Page take."]


async def test_an_edit_passes_its_message_to_every_version():
    writer = Writer()
    state = {
        "social_connection_id": IG, "social_connection_platform": "instagram", "_social_connection_data": {},
        "social_connection_ids": [IG, FB], CONTEXTS_KEY: {FB: {"platform": "facebook", "username": "page"}},
        # The page's version was written for it: the edit rewrites it (else the shared text).
        "posts": [{"id": "p1", "post": "Spring sale.", "parts": None, "is_thread": False,
                   "per_connection_settings": {FB: {"parts_override": ["Spring on the page."]}}}],
        "_pending_update:p1": {"post_id": "p1", "content": "[SALE] Spring sale.", "parts": None},
        "_turn_message": "start it with [SALE]",
    }
    ctx = FakeCtx(state=state)

    async def no_style(*_a):
        return ""

    await refresh_edited_versions(ctx, write=writer, style=no_style)
    assert writer.briefs and all("start it with [SALE]" in b for _r, b in writer.briefs)

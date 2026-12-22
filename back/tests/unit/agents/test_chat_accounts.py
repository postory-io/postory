"""Each post owns its accounts; "Write for" is only the default for new posts.

Here: a default change moves no post (the board is pinned first, archived posts too), a new post is
stamped with its own accounts (none at all: ``accounts_cleared``), a create may name any network, and a media
blocker says its real cause.
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.pipeline.destination_account import account_pick, several_networks, version_accounts
from app.agents.graph.pipeline.versions import chat_accounts
from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY
from app.services.sessions.account_set import (
    SET_VERSION_KEY, SetRefused, pin_board, pin_delta, posts_account_ids, set_default, shown_account_ids, stamp,
)
from app.services.sessions.accounts import CONTEXTS_KEY, IDS_KEY, chat_account_ids
from app.services.sessions.card_change import _accounts_of
from app.services.studio_placement import MCP_ORIGIN, STUDIO_ORIGIN_KEY
from tests.factories import make_x_connection
from tests.factories.connections import make_linkedin_connection, make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture)
from tests.unit.agents.test_setup_undo import user  # noqa: F401  (fixture)

X, YT, TH, LI = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222",
                 "33333333-3333-4333-8333-333333333333", "44444444-4444-4444-8444-444444444444")
CONNECTED = [{"id": X, "platform": "x", "username": "me_x"}, {"id": YT, "platform": "youtube", "username": "me_yt"},
             {"id": TH, "platform": "threads", "username": "me_th"},
             {"id": LI, "platform": "linkedin", "username": "Me Li"}]


def _chat(ids, posts=(), **extra) -> dict:
    platform = {a["id"]: a["platform"] for a in CONNECTED}
    state = {"_turn_message": "", "_timezone": "UTC", "posts": [deepcopy(p) for p in posts],
             "_connected_accounts": deepcopy(CONNECTED), IDS_KEY: list(ids),
             CONTEXTS_KEY: {i: {"platform": platform[i], "username": i[:4]} for i in ids[1:]}}
    if ids:
        state.update(social_connection_id=ids[0], social_connection_platform=platform[ids[0]],
                     _social_connection_data={"platform": platform[ids[0]]})
    return {**state, **extra}


# --- one post per network, each on its one account ----------------------------------------------------------- #
@pytest.mark.parametrize("network,account", [("youtube", YT), ("x", X), ("threads", TH)])
def test_a_create_for_one_network_goes_to_that_account_alone(network, account):
    """Chat: default X (main) + YouTube + Threads; create network=youtube / x / threads. Each post goes
    to that network's account only — no version for the others, nothing at the turn's end moves it. YouTube is a
    preview network: an admin may use it."""
    from types import SimpleNamespace

    from app.services.networks.registry import acting_for

    state = _chat([X, YT, TH])
    with acting_for(SimpleNamespace(is_admin=True, is_app_reviewer=False)):
        pick = account_pick(state, network)
    state[TURN_DESTINATION_ACCOUNT_KEY] = pick
    assert [a[0] for a in version_accounts(state, chat_accounts(state))] == [account]
    post = {"id": "p1", "post": "hello", "accounts_set": True,
            **({"social_connection_id": pick["id"]} if pick["status"] == "picked" else {})}
    stamped = stamp(state, post)
    assert _accounts_of(state, stamped) == [account] and stamped["social_connection_id"] == account
    pin_board({**state, "posts": [stamped]})  # a later default change: still there
    assert _accounts_of(state, stamp(state, stamped)) == [account]


def test_a_create_naming_two_networks_in_a_chat_with_no_default_goes_to_both():
    """Acceptance 7: several_networks resolved every named network (it took the first, dropped the rest)."""
    state = _chat([])
    pick = several_networks(state, ["x", "threads"])
    assert (pick["status"], pick["id"], [p["id"] for p in pick["also"]]) == ("picked", X, [TH])
    state[TURN_DESTINATION_ACCOUNT_KEY] = pick
    assert [a[0] for a in version_accounts(state, chat_accounts(state))] == [X, TH]
    assert chat_account_ids(state) == []  # the default stays empty


def test_v2_create_names_networks_as_a_list_and_any_network_passes():
    plan = post_plan({}, CreateAction(kind="create", brief="b", networks=["X", "Threads"],
                                      network_quote="for X and Threads"))
    assert (plan["destination_platform"], plan["also_destinations"]) == ("x", ["threads"])
    legacy = post_plan({}, CreateAction.model_validate({"kind": "create", "brief": "b", "network": "LinkedIn",
                                                        "network_quote": "LinkedIn"}))
    assert (legacy["destination_platform"], legacy["also_destinations"]) == ("linkedin", [])
    plain = post_plan({}, CreateAction(kind="create", brief="b"))
    assert (plain["destination_platform"], plain["also_destinations"], plain["destination_quote"]) == (None, [], "")


def test_v2_never_refuses_a_network_outside_write_for():
    from app.agents.graph.agent_v2.validate import HINTS, check_create

    state = _chat([X], _turn_message="write a LinkedIn post about tea")
    errors = check_create(state, 1, CreateAction(kind="create", brief="tea", networks=["linkedin"],
                                                 network_quote="LinkedIn"), [])
    assert errors == [] and "network_not_in_chat" not in HINTS


# --- stamping and pinning ---------------------------------------------------------------------------------------- #
def test_a_post_reading_the_chats_main_is_pinned_to_it_and_an_explicit_one_is_left_alone():
    explicit = {"id": "p2", "social_connection_id": TH, "accounts_set": True,
                "per_connection_settings": {X: {"target": True}}}
    state = _chat([X, TH], [{"id": "p1", "accounts_set": True}, explicit],
                  archived_posts=[{"id": "a1", "accounts_set": True}], **{SET_VERSION_KEY: 1})
    assert pin_board(state) is True
    p1, p2 = state["posts"]
    assert p1["social_connection_id"] == X and p2 == explicit
    assert state["archived_posts"][0]["social_connection_id"] == X  # History restores it as it was
    assert pin_board(state) is False                                 # once pinned, nothing to pin


def test_a_post_on_no_account_stays_on_none_when_a_default_comes():
    """Acceptance 9: a create in a chat with no default is stamped ``accounts_cleared``."""
    state = _chat([])
    post = stamp(state, {"id": "p1", "accounts_set": True})
    assert post["accounts_cleared"] is True and post["social_connection_id"] is None
    later = _chat([X], [post])
    assert _accounts_of(later, later["posts"][0]) == []


def test_a_post_with_marks_but_no_main_takes_its_first_mark_as_main():
    state = _chat([], [{"id": "p1", "per_connection_settings": {TH: {"target": True, "content_override": "t"}}}])
    pin_board(state)
    post = state["posts"][0]
    assert post["social_connection_id"] == TH and "target" not in post["per_connection_settings"][TH]
    assert post["per_connection_settings"][TH]["content_override"] == "t"


def test_a_chat_from_before_pins_what_its_posts_read_legacy_network_and_chat_accounts_too():
    """Acceptance 5: a chat with no version flag — a post written for Threads reads Threads (legacy_main), a bare
    card on the chat's main reads the chat's others (legacy_chat_accounts); pinned, both stay after a switch."""
    written = {"id": "p1", "content_platform": "threads"}
    bare = {"id": "p2"}
    state = _chat([X, LI], [written, bare], archived_posts=[{"id": "a1", "content_platform": "threads"}])
    delta = pin_delta(state)
    assert delta[SET_VERSION_KEY] == 1
    p1, p2 = delta["posts"]
    assert p1["social_connection_id"] == TH
    assert p2["social_connection_id"] == X and p2["per_connection_settings"] == {LI: {"target": True}}
    assert p2["accounts_set"] is True
    assert delta["archived_posts"][0]["social_connection_id"] == TH
    after = {**_chat([LI]), **delta}
    assert [_accounts_of(after, p) for p in after["posts"]] == [[TH], [X, LI]]
    assert "posts" not in state or state["posts"][0] == written  # pin_delta writes nothing itself


def test_a_pinned_chat_needs_no_pin_and_an_ai_apps_chat_is_never_pinned():
    pinned = _chat([X], [{"id": "p1", "social_connection_id": X}], **{SET_VERSION_KEY: 1})
    assert pin_delta(pinned) == {}
    mcp = _chat([X], [{"id": "p1"}], **{STUDIO_ORIGIN_KEY: MCP_ORIGIN})
    assert pin_delta(mcp) == {} and stamp(mcp, mcp["posts"][0]) is mcp["posts"][0]


def test_what_the_chat_shows_is_its_default_and_its_posts_accounts():
    state = _chat([X], [{"id": "p1", "social_connection_id": YT}, {"id": "p2", "social_connection_id": TH,
                                                                    "per_connection_settings": {X: {"target": True}}}],
                  **{SET_VERSION_KEY: 1})
    assert posts_account_ids(state) == [YT, TH, X]
    assert shown_account_ids(state) == [X, YT, TH]


# --- set_default (Write for, the accounts action) ---------------------------------------------------------------- #
@pytest.mark.db
def test_write_for_changes_the_default_only_and_moves_no_post(db, user):
    """Acceptance 2 and 4: the default switches to LinkedIn; a post on X + Threads and a post that read the
    chat's X keep their accounts."""
    x, th, li = make_x_connection(db, user), make_threads_connection(db, user), make_linkedin_connection(db, user)
    db.commit()
    both = {"id": "p1", "social_connection_id": str(x.id), "accounts_set": True,
            "per_connection_settings": {str(th.id): {"target": True}}}
    state = {"_user_id": str(user.id), "social_connection_id": str(x.id), "social_connection_platform": "x",
             IDS_KEY: [str(x.id)], CONTEXTS_KEY: {}, SET_VERSION_KEY: 1,
             "posts": [deepcopy(both), {"id": "p2", "accounts_set": True}]}
    change = set_default(db, user, state, ids=[str(li.id)])
    assert (change.before, change.ids, change.changed) == ([str(x.id)], [str(li.id)], True)
    assert chat_account_ids(state) == [str(li.id)] and state["social_connection_platform"] == "linkedin"
    p1, p2 = state["posts"]
    assert p1 == both
    assert _accounts_of(state, p2) == [str(x.id)]


@pytest.mark.db
def test_a_default_change_is_refused_past_the_cap_on_none_and_in_an_ai_apps_chat(db, user):
    x = make_x_connection(db, user)
    db.commit()
    state = {"_user_id": str(user.id), "social_connection_id": str(x.id), IDS_KEY: [str(x.id)], "posts": []}
    with pytest.raises(SetRefused) as last:
        set_default(db, user, deepcopy(state), remove=[str(x.id)])
    with pytest.raises(SetRefused) as many:
        set_default(db, user, deepcopy(state), ids=[X, YT, TH, LI, str(x.id), "55555555-5555-4555-8555-555555555555"])
    with pytest.raises(SetRefused) as app:
        set_default(db, user, {**deepcopy(state), STUDIO_ORIGIN_KEY: MCP_ORIGIN}, ids=[str(x.id)])
    assert (last.value.code, many.value.code, app.value.code) == ("last_account", "too_many_accounts", "drafts_only")


def test_the_accounts_action_reply_says_the_posts_already_written_stay():
    from app.agents.graph.pipeline.schedule_setup_ops import _setup_text

    line = _setup_text(_chat([X]), {"op": "set_accounts", "ok": True, "code": "chat_accounts_set",
                                   "connection_ids": [LI], "params": {"added": [LI], "removed": [X]}})
    assert "New posts in this chat now go to" in line and "keep their accounts" in line


def test_one_per_post_cap_on_every_surface():
    from app.agents.graph.pipeline.schedule_setup_ops import MAX_ACCOUNTS
    from app.mcp.draft_inputs import MAX_DRAFT_ACCOUNTS
    from app.schemas.session import UpdateSessionPostRequest

    field = UpdateSessionPostRequest.model_fields["target_connection_ids"]
    assert MAX_ACCOUNTS == MAX_DRAFT_ACCOUNTS == next(m.max_length for m in field.metadata if hasattr(m, "max_length"))


# --- the media blocker says its cause ------------------------------------------------------------------------------ #
def test_a_media_blocker_names_its_real_cause():
    """Acceptance 1: the 366.7 s video on Threads read "needs media"; it shows the server's own message."""
    from app.agents.graph.pipeline.blocker_line import _why

    state = _chat([X, TH])
    too_long = {"kind": "media", "code": "video_too_long", "field": "media", "account_id": TH,
                "message": "Threads doesn't accept videos longer than 5 minutes."}
    assert _why(state, too_long) == "Threads doesn't accept videos longer than 5 minutes"
    story = {"kind": "media", "code": "video_too_long", "message": "Instagram Story accepts videos up to 60 seconds."}
    feed = {"kind": "media", "code": "video_too_long", "message": "Instagram accepts videos up to 15 minutes."}
    assert (_why(state, story), _why(state, feed)) == ("Instagram Story accepts videos up to 60 seconds",
                                                       "Instagram accepts videos up to 15 minutes")
    assert _why(state, {"kind": "media", "code": "media_required", "message": "x"}) == "needs media"
    assert _why(state, {"kind": "media", "code": "required_media_kind"}) == "needs a video"
    assert _why(state, {"kind": "media", "code": "too_many_media"}) == "its media"


def test_the_threads_too_long_issue_carries_its_limit_in_the_message():
    """The message the line shows is the preflight's own, naming Threads' 5-minute cap."""
    from types import SimpleNamespace

    from app.services.publish_media_preflight import collect_threads_media_issues

    video = SimpleNamespace(media_type="video", duration_seconds=366.7, width=1080, frame_rate=30, file_size=10,
                            mime_type="video/mp4")
    [issue] = [i for i in collect_threads_media_issues([video]) if i.code == "video_too_long"]
    assert issue.message == "Threads doesn't accept videos longer than 5 minutes"


def test_a_photo_beside_a_long_video_is_refused_only_for_what_it_brings():
    """A batch: a 366.7 s video on the post, then the cover photo. Threads takes a photo beside a
    video, so the held video's length (its own issue line) never refuses the photo; where the mix itself is
    refused, the photo's line says so — never the video-length text."""
    from types import SimpleNamespace

    from app.services.chat_attachments.attach import NOT_ALLOWED, room_refusal
    from app.services.posts.media_url_rules import _Candidate

    video = SimpleNamespace(media_type="video", mime_type="video/mp4", file_size=169_251, duration_seconds=366.7,
                            frame_rate=2.0, width=640, height=360)
    cover = _Candidate("image", "image/png", 4_354)
    assert room_refusal("threads", [video], cover) is None
    for platform, words in (("x", "X supports up to 20 images, 1 GIF, or 1 video, not mixed media"),
                            ("bluesky", "Bluesky supports up to 4 images or 1 video, not mixed media"),
                            ("linkedin", "LinkedIn supports up to 20 images or 1 video, not mixed media")):
        refused = room_refusal(platform, [video], cover)
        assert (refused.code, refused.message) == (NOT_ALLOWED, words), platform
    # The new media's own limit still refuses it: a second over-long video on Threads.
    long_video = _Candidate("video", "video/mp4", 169_251)
    long_video.duration_seconds = 366.7
    refused = room_refusal("threads", [], long_video)
    assert refused is not None and "5 minutes" in refused.message


# --- kept from the file (still true) --------------------------------------------------------------------------- #
def test_a_reply_names_a_handle_with_an_at_and_a_name_without_one():
    from app.agents.shared.networks import account_handle

    assert account_handle("x", "me_x") == "@me_x" and account_handle("threads", "@me_th") == "@me_th"
    assert account_handle("linkedin", "Janet Roe") == "Janet Roe"
    assert account_handle("linkedin", None) == ""


def test_a_pull_keeps_the_cards_version_of_an_account_it_is_not_on():
    from app.services.sessions.draft_pull import differs, pull_drafts

    card = {"id": "p1", "post": "hello", "social_connection_id": X, "saved_draft_id": "d1",
            "updated_at": "t1", "saved_revision": "t1",
            "per_connection_settings": {TH: {"content_override": "Threads words"}}}
    state = {"social_connection_id": X, "posts": [card]}
    draft = {"id": "d1", "parts": ["hello"], "social_connection_id": X, "per_connection_settings": {}}
    assert not differs(state, card, draft)
    edited = {**draft, "parts": ["hello again"]}
    [pulled], _history, _ids = pull_drafts(state, {"p1": edited}, "t2")
    assert pulled["post"] == "hello again" and pulled["per_connection_settings"][TH]["content_override"] == "Threads words"


def test_v2_opens_a_calendar_post_onto_the_board_with_no_change():
    from app.agents.graph.agent_v2.actions import ManageAction
    from app.agents.graph.agent_v2.calendar_adapters import _CALENDAR_MANAGE, judged
    from app.agents.graph.agent_v2.validate import check_manage

    cal = "cal:44444444-4444-4444-8444-444444444444"
    state = {"posts": [{"id": "b1"}]}
    assert check_manage(state, 1, ManageAction(kind="manage", op="open", targets=[cal]), []) == []
    made = check_manage(state, 1, ManageAction(kind="manage", op="open", targets=["$1"]), [])
    assert "open_needs_cal" in [e["code"] for e in made]
    assert _CALENDAR_MANAGE["open"] == "open"
    opened = {"op": "open", "ok": True, "code": "opened", "post_id": cal[4:], "session_post_id": "b2"}
    assert judged([opened], opens=True) == (True, []) and judged([opened]) == (False, [])


def test_a_named_network_line_names_a_linkedin_account_without_at():
    from app.agents.graph.pipeline.destination_account import _handle

    assert (_handle("Jane Doe", "linkedin"), _handle("me_x", "x"), _handle(None, "x")) == ("Jane Doe", "@me_x", "")


def test_a_threads_version_is_written_in_the_posts_language_not_its_accounts():
    """A Ukrainian chat: the post is written for X in English (its account's language); the Threads account posts
    in Ukrainian and its style examples are Ukrainian. Its version's brief names English outright (the local walk
    11-29: one post, an English X text and a Ukrainian Threads version)."""
    import asyncio

    from app.agents.graph.pipeline.schemas import WriterOutput
    from app.agents.graph.pipeline.versions import build_versions
    from app.agents.tools.post_language import language_stamp

    text = "Zero views on Threads? It might be a shadowban, and you can test it yourself."
    post = {"post": text, "parts": None, **language_stamp(text, "English")}
    briefs: list[str] = []

    async def write(brief, run_id, target):
        briefs.append(brief)
        return WriterOutput(text="Zero views? Test for a shadowban yourself.")

    async def style(account_id, context, sample):
        return "Нуль переглядів у Threads? Ось як перевірити тіньовий бан."

    asyncio.run(build_versions(post, [("x-1", "x", {}), ("th-1", "threads", {"username": "me_th"})],
                               write=write, style=style, per_network=True))
    [brief] = briefs
    assert "Write it in English, the post's language" in brief
    # A post whose text changed since (no language known) names none: the brief's "keep its language" stands.
    briefs.clear()
    asyncio.run(build_versions({**post, "post": text + " Edited."}, [("x-1", "x", {}), ("th-1", "threads", {})],
                               write=write, style=style, per_network=True))
    assert "Write it in" not in briefs[0]


@pytest.mark.usefixtures("fake_redis")
async def test_a_receipt_line_is_translated_when_the_translator_corrects_itself(monkeypatch):
    """The set_accounts receipt in a Ukrainian chat: Haiku wrote «…», then a note and a
    corrected copy — four lines for two, refused twice, the English kept. Its answer's last <translation> block
    is the translation now."""
    from app.agents.graph.reply_language import localize_reply
    from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

    answer = ("<translation>Допис 1 тепер іде до X.\n- Прибрано Threads [[ACCOUNT_A]].</translation>\n\n"
              "Hmm, the instructions say to use «пост», never «допис». Corrected:\n\n"
              "<translation>Пост 1 тепер іде до X.\n- Прибрано Threads [[ACCOUNT_A]].</translation>")
    llm = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(lambda call: answer, repeat_last=True))
    state = {"_reply_language": "Ukrainian",
             "_connected_accounts": [{"id": "th-1", "platform": "threads", "username": "janet.roe"}]}
    out = await localize_reply(state, "Post 1 now goes to X.\n- Took Threads @janet.roe off.")
    assert out == "Пост 1 тепер іде до X.\n- Прибрано Threads @janet.roe."
    assert len(llm.calls) == 1 and "between <translation> and </translation>" in str(llm.calls[0])


@pytest.mark.parametrize("network,quote,account", [("youtube", "на YouTube", YT), ("x", "на X", X),
                                                   ("linkedin", "на LinkedIn", LI)])
def test_a_v2_create_for_one_network_lands_on_its_account_alone_through_the_plan(network, quote, account):
    """Prod: Write for Threads (main) + YouTube + X; create networks=["youtube"]. The plan's
    destination type was fixed at import, outside any turn, with no preview network: "youtube" became None, and the
    post went on Threads with X and YouTube marked. Through the plan now: YouTube, X (in
    the default, not its main) and LinkedIn (outside it) each land on that network's account alone."""
    from types import SimpleNamespace

    from app.agents.graph.pipeline.destination_account import apply_destination_account, resolve_destination_account
    from app.agents.graph.pipeline.schemas import PostPlan
    from app.agents.tools.post_limits import set_turn_destination
    from app.services.networks.registry import acting_for

    state = _chat([TH, YT, X], _turn_message=f"Додай це відео {quote}. Заголовок: \"Test\".")
    with acting_for(SimpleNamespace(is_admin=False, is_app_reviewer=False)):
        plan = PostPlan.model_validate(post_plan(state, CreateAction(kind="create", brief="b", networks=[network],
                                                                     network_quote=quote)))
        assert plan.destination_platform == network
        set_turn_destination(state, plan.destination_platform, plan.destination_quote, plan.also_destinations)
        resolve_destination_account(state, [], plan)
    state["_pending_post:p1"] = {"id": "p1", "post": "hello"}
    apply_destination_account(state, "p1")
    assert [a[0] for a in version_accounts(state, chat_accounts(state))] in ([account], [])
    post = stamp(state, {**state["_pending_post:p1"], "accounts_set": True})
    assert _accounts_of(state, post) == [account]


def test_a_preview_network_outside_a_turn_or_for_a_user_without_access_is_still_no_destination():
    from types import SimpleNamespace

    from app.agents.tools.post_limits import validated_destination
    from app.services.networks.registry import acting_for

    state = {"_turn_message": "Додай це відео на Google Business Profile."}
    quote = "на Google Business Profile"
    assert validated_destination(state, "google_business", quote) is None
    with acting_for(SimpleNamespace(is_admin=False, is_app_reviewer=False)):
        assert validated_destination(state, "google_business", quote) is None
    with acting_for(SimpleNamespace(is_admin=True, is_app_reviewer=False)):
        assert validated_destination(state, "google_business", quote) == "google_business"


# --- a batch of two creates: each writer reads its own brief alone --------------------------------- #
QA_BATCH = {"turn": "t1", "actions": [
    {"kind": "create", "networks": ["youtube"], "photos": [1],
     "brief": "Відео для YouTube. Назва: «Синій кадр». Опис: «Коротка проба генерації відео». Мова: українська."},
    {"kind": "create", "networks": ["x", "threads"], "photos": [1],
     "brief": "Спільний пост для X і Threads із відео, у якому сказати, що воно повністю створене штучним "
              "інтелектом. Мова: українська."}]}
QA_MESSAGE = ("Додай відео на YouTube, назва «Синій кадр», опис «Коротка проба генерації відео». І пост на X і "
              "Threads з цим відео: скажи, що воно повністю створене штучним інтелектом.")


@pytest.mark.parametrize("batch,scope,alone", [(QA_BATCH, "a1", True), (QA_BATCH, None, False),
                                               ({"turn": "t1", "actions": QA_BATCH["actions"][:1]}, "a1", True)])
async def test_a_create_writer_in_a_batch_of_two_creates_never_reads_the_whole_message(monkeypatch, batch, scope,
                                                                                         alone):
    """The YouTube writer read the user's whole message ahead of its brief and wrote the X/Threads post's AI-made
    line into the YouTube post. In a v2 batch of 2+ creates it gets its brief alone, and a lone create too (
    the message may hold an edit's ask); a run outside a batch (the old graph) still reads the message first."""
    from google.genai import types

    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
    from app.agents.graph.pipeline import writers
    from app.agents.shared.constants import RUN_SCOPE_KEY
    from tests.support.fakes.graph import FakeCtx

    built = []
    monkeypatch.setattr(writers, "create_graph_writer", lambda slug, brief_only=None, turn=None, routes=None,
                        instruction=None: built.append((brief_only, turn)) or "writer")
    state = {BATCH_KEY: batch, RUN_SCOPE_KEY: scope}
    ctx = FakeCtx(state, responses=[{"text": "Синій кадр"}])
    ctx.user_content = types.Content(role="user", parts=[types.Part(text=QA_MESSAGE)])
    brief = "## Your task\n" + batch["actions"][0]["brief"]
    await writers.run_writer_attempt(ctx, "sonnet", brief, "post0-try1")
    [(brief_only, turn)] = built
    if alone:
        assert brief_only == brief and turn is None
    else:
        assert brief_only is None and turn is not None and QA_MESSAGE in turn.parts[0].text


def test_a_brief_read_alone_names_the_requests_language():
    """With no language resolved, a writer that reads its brief alone cannot follow "the language of the user's
    request": the brief names the language the turn's message is in."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
    from app.agents.graph.pipeline.briefs import build_brief
    from app.agents.graph.pipeline.planner import normalize_plan
    from app.agents.graph.pipeline.schemas import PostPlan
    from app.agents.graph.reply_language import TURN_LANGUAGE_KEY
    from app.agents.shared.constants import RUN_SCOPE_KEY

    state = _chat([TH, X], _turn_message=QA_MESSAGE, **{TURN_LANGUAGE_KEY: "Ukrainian"})
    norm = normalize_plan(state, PostPlan(brief=QA_BATCH["actions"][1]["brief"], sub_mode="CREATE"))
    alone = build_brief({**state, BATCH_KEY: QA_BATCH, RUN_SCOPE_KEY: "a2"}, norm, 0, 1, None, "", "", "", "")
    assert "OUTPUT LANGUAGE: write in Ukrainian, the language of the user's request" in alone
    with_message = build_brief(state, norm, 0, 1, None, "", "", "", "")
    assert "OUTPUT LANGUAGE: write in the language of the user's request" in with_message

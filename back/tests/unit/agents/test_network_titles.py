"""A title and tags for networks whose posts carry them (pipeline/network_titles.py).

Writers are stubbed (``write=``, ``versions.run_writer_attempt``): no test calls a model.
Covers the provider-contract rule, the fit through each network's settings model, the
brief ask (absent for X-only posts), the main and the extra accounts' entries, and an
edit's re-adaptation keeping or replacing a title — never blanking it.
"""

from types import SimpleNamespace

from app.agents.graph.pipeline import network_titles as nt
from app.agents.graph import finalize
from app.agents.graph.pipeline import versions
from app.agents.graph.pipeline.network_edit import NO_VERSION
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.pipeline.writers import parse_writer_output
from app.services.networks.settings_models import YOUTUBE_TAGS_MAX, youtube_tags_length
from app.services.sessions.accounts import CONTEXTS_KEY
from tests.support.fakes.graph import FakeCtx

YT, X1, PIN = "yt-1", "x-1", "pin-1"
CONTEXTS = {
    YT: {"platform": "youtube", "username": "chan", "thread_state": "unsupported"},
    X1: {"platform": "x", "username": "me", "verified_type": None, "thread_state": "available"},
    PIN: {"platform": "pinterest", "username": "pins", "thread_state": "unsupported"},
}
# A turn whose user asked for a text per network: only then is a writer asked for each version.
PER_NETWORK = SimpleNamespace(keep_wording=False, plan=SimpleNamespace(per_network=True, brief=""))


def chat(main: str, *extra: str, post: dict | None = None) -> dict:
    state = {
        "social_connection_id": main,
        "social_connection_platform": CONTEXTS[main]["platform"],
        "_social_connection_data": CONTEXTS[main],
        "social_connection_ids": [main, *extra],
        CONTEXTS_KEY: {cid: CONTEXTS[cid] for cid in extra},
    }
    if post is not None:
        state[f"_pending_post:{post['id']}"] = post
    return state


def a_post() -> dict:
    return {"id": "p1", "post": "How we cut our build time in half.", "parts": None, "is_thread": False}


def test_rules_come_from_the_provider_contract():
    yt, pin = nt.title_rule("youtube"), nt.title_rule("pinterest")
    assert (yt.field, yt.max_chars, yt.tags_field) == ("title", 100, "tags")
    assert (pin.field, pin.max_chars, pin.tags_field) == ("title", 100, None)
    assert all(nt.title_rule(p) is None for p in ("x", "threads", "bluesky", "linkedin", None, "nope"))


def test_title_is_cut_at_a_word_and_cleaned():
    rule = nt.title_rule("youtube")
    long = "Why " + "really " * 30 + "fast builds matter"
    fitted = nt.fit_title(rule, long)
    assert len(fitted) <= 100 and not fitted.endswith(" ") and long.startswith(fitted)
    assert nt.fit_title(rule, '"<b>Ship</b> it"') == "b Ship /b it"
    assert nt.fit_title(rule, "   ") is None and nt.fit_title(rule, None) is None


def test_tags_drop_what_the_model_refuses_and_fit_the_total():
    rule = nt.title_rule("youtube")
    assert nt.fit_tags(rule, ["#devops", "ci/cd", "devops", "", 7]) == ["devops", "ci/cd"]
    many = [f"keyword number {n}" for n in range(60)]
    fitted = nt.fit_tags(rule, many)
    assert fitted and youtube_tags_length(fitted) <= YOUTUBE_TAGS_MAX and fitted == many[:len(fitted)]
    assert nt.fit_tags(nt.title_rule("pinterest"), ["a"]) == []


def test_parser_keeps_title_and_tags():
    out = parse_writer_output('{"text": "Body", "parts": null, "title": "T", "tags": ["a", 3, "b"]}')
    assert (out.title, out.tags) == ("T", ["a", "b"])
    plain = parse_writer_output('{"text": "Body", "parts": null}')
    assert plain.title is None and plain.tags is None


def test_brief_asks_only_for_a_title_network():
    assert nt.post_title_rules(chat(X1)) == []
    assert nt.title_brief_section(nt.post_title_rules(chat(X1))) == ""
    section = nt.title_brief_section(nt.post_title_rules(chat(X1, YT)))
    assert '"title"' in section and "100 characters" in section and '"tags"' in section
    pin_only = nt.title_brief_section(nt.post_title_rules(chat(PIN)))
    assert '"title"' in pin_only and '"tags"' not in pin_only


def _kept_text_brief(main: str, language=None, **plan) -> str:
    """The brief of a chat v2 create over the user's own English text, the command in Ukrainian."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
    from app.agents.graph.pipeline.briefs import build_brief
    from app.agents.graph.pipeline.planner import normalize_plan
    from app.agents.graph.pipeline.schemas import PostPlan
    from app.agents.graph.reply_language import TURN_LANGUAGE_KEY
    from app.agents.shared.constants import RUN_SCOPE_KEY

    text = "We cut our build time in half. Here is what we changed."
    state = {**chat(main), TURN_LANGUAGE_KEY: "Ukrainian", "user_preferences": {},
             "_turn_message": f"Зроби пост, збережи кожне слово: {text}",
             BATCH_KEY: {"turn": "t1", "actions": [{"kind": "create", "brief": "b"}]}, RUN_SCOPE_KEY: "a1"}
    fields = {"brief": "Оформи пост", "sub_mode": "FROM_TEXT", "source_text": text, "keep_wording": True,
              "keep_wording_quote": "збережи кожне слово", **plan}
    norm = normalize_plan(state, PostPlan(**fields))
    assert norm.languages == [None] and norm.keep_wording is bool(fields["keep_wording"])
    return build_brief(state, norm, 0, 1, language, "", "", "", "")


def test_a_kept_texts_title_tags_and_language_follow_the_text_never_the_command():
    """An English text kept word for word under a Ukrainian command came back with
    Ukrainian tags and a Ukrainian stamp: the brief said to write in the command's language."""
    for plan in ({}, {"sub_mode": "FORMAT", "keep_wording": False, "keep_wording_quote": ""}):
        brief = _kept_text_brief(YT, **plan)
        assert brief.count("OUTPUT LANGUAGE") == 1 and "write in Ukrainian" not in brief
        assert 'this post is in the language of the user\'s text in "Source text" below' in brief
        assert "the title, the tags and the language you name" in brief and '"tags"' in brief
    # No title network: the same rule for the stamp, no title asked.
    plain = _kept_text_brief(X1)
    assert 'the language of the user\'s text in "Source text" below' in plain and "write in Ukrainian" not in plain
    assert "the title" not in plain.split("OUTPUT LANGUAGE", 1)[1].split("\n", 1)[0]
    # A language the plan names, or a text the writer may rewrite: as before.
    assert "OUTPUT LANGUAGE: Write in German. This overrides" in _kept_text_brief(YT, language="German")
    rewritten = _kept_text_brief(YT, keep_wording=False, keep_wording_quote="")
    assert "OUTPUT LANGUAGE: write in Ukrainian, the language of the user's request" in rewritten


async def test_the_only_youtube_account_gets_title_and_tags():
    post = a_post()
    ctx = FakeCtx(state=chat(YT, post=post))
    copy = {"title": "Half the build time", "tags": ["ci", "builds"]}
    await versions.add_network_versions(ctx, "s", None, {"success": True, "post_id": "p1"}, title=copy)
    assert ctx.state["_pending_post:p1"]["per_connection_settings"] == {
        YT: {"title": "Half the build time", "tags": ["ci", "builds"]}}


async def test_an_x_only_post_stays_without_settings():
    ctx = FakeCtx(state=chat(X1, post=a_post()))
    await versions.add_network_versions(ctx, "s", None, {"success": True, "post_id": "p1"},
                                        title={"title": "T", "tags": ["a"]})
    assert "per_connection_settings" not in ctx.state["_pending_post:p1"]


async def test_x_main_youtube_extra_gets_the_shared_text_and_the_main_title(monkeypatch):
    """YouTube takes the post as written for X and the main writer's title (one text everywhere;
    was a YouTube version with its own title)."""
    briefs = {}

    async def write(brief, run_id, target):
        briefs[target.profile.platform] = brief
        return WriterOutput(text="A longer description for the video.", title="Video title", tags=["ci"])

    ctx = FakeCtx(state=chat(X1, YT, post=a_post()))
    await versions.add_network_versions(ctx, "s", SimpleNamespace(keep_wording=False),
                                        {"success": True, "post_id": "p1"}, write=write, style=None,
                                        title={"title": "Main title", "tags": ["main"]})
    settings = ctx.state["_pending_post:p1"]["per_connection_settings"]
    assert settings[YT] == {"target": True, "title": "Main title", "tags": ["main"]}
    assert X1 not in settings and briefs == {}


async def test_youtube_main_x_extra_gets_the_main_title():
    briefs = []

    async def write(brief, run_id, target):
        briefs.append(brief)
        return WriterOutput(text="Short X post.")

    ctx = FakeCtx(state=chat(YT, X1, post=a_post()))
    await versions.add_network_versions(ctx, "s", PER_NETWORK,
                                        {"success": True, "post_id": "p1"}, write=write, style=None,
                                        title={"title": "Main title", "tags": ["main"]})
    settings = ctx.state["_pending_post:p1"]["per_connection_settings"]
    assert settings[YT] == {"title": "Main title", "tags": ["main"]}
    assert "title" not in settings[X1] and settings[X1]["target"] is True
    assert len(briefs) == 1 and '"title"' not in briefs[0]  # X's version is asked no title


async def test_a_version_that_keeps_the_shared_text_still_gets_the_main_title():
    asked = []

    async def write(brief, run_id, target):
        asked.append(target.profile.platform)
        return None  # nothing usable: the shared text stands

    ctx = FakeCtx(state=chat(X1, YT, post=a_post()))
    await versions.add_network_versions(ctx, "s", PER_NETWORK,
                                        {"success": True, "post_id": "p1"}, write=write, style=None,
                                        title={"title": "Main title", "tags": []})
    assert ctx.state["_pending_post:p1"]["per_connection_settings"][YT] == {"target": True, "title": "Main title"}
    assert set(asked) == {"youtube"}


async def test_an_edit_keeps_the_title_when_its_version_returns_none():
    post = {**a_post(), "per_connection_settings": {
        YT: {"target": True, "title": "Old title", "tags": ["old"], "privacy_status": "unlisted"}}}

    async def write(brief, run_id, target):
        return WriterOutput(text="Shorter description.")

    outcome = await versions.build_versions(post, versions.chat_accounts(chat(X1, YT)), write=write, per_network=True)
    assert outcome.settings[YT] == {"target": True, "title": "Old title", "tags": ["old"],
                                    "privacy_status": "unlisted", "parts_override": ["Shorter description."]}


async def test_a_version_never_replaces_or_blanks_a_title_and_an_edit_fills_no_missing_one():
    post = {**a_post(), "per_connection_settings": {YT: {"target": True, "title": "Typed by the user"}}}

    async def renamed(brief, run_id, target):
        return WriterOutput(text="New description.", title="New title", tags=["new"])

    async def blank(brief, run_id, target):
        return WriterOutput(text="New description.", title="   ")

    for write in (renamed, blank):
        kept = await versions.build_versions(post, versions.chat_accounts(chat(X1, YT)), write=write, per_network=True)
        assert kept.settings[YT]["title"] == "Typed by the user" and "tags" not in kept.settings[YT]

    untitled = {**a_post(), "per_connection_settings": {YT: {"target": True}}}
    filled = await versions.build_versions(untitled, versions.chat_accounts(chat(X1, YT)), write=renamed, per_network=True)
    assert (filled.settings[YT]["title"], filled.settings[YT]["tags"]) == ("New title", ["new"])
    # an edit of the post sets no new setting ("replace only its shared text" added a title and tags)
    edited = await versions.build_versions(untitled, versions.chat_accounts(chat(X1, YT)), write=renamed, titles=False, per_network=True)
    assert edited.settings[YT] == {"target": True, "parts_override": ["New description."]}


def test_an_edits_version_brief_asks_no_title():
    # an edit stores no version title or tags, so its brief asks none
    target = versions.Target(versions.Profile("youtube", 5000), [YT], "chan", CONTEXTS[YT], False,
                             ["How we cut our build time in half."])
    asked = versions.version_brief(target, "x", "")
    assert "## Title" in asked and '"title"' in asked and '"tags"' in asked
    edit = versions.version_brief(target, "x", "", titles=False)
    assert "## Title" not in edit and '"title"' not in edit and '"tags"' not in edit
    assert edit == asked.split("\n\n## Title")[0]


async def test_an_edits_versions_are_asked_no_title_and_a_translation_is():
    briefs: dict[bool, str] = {}

    async def write(brief, run_id, target):
        briefs[titles] = brief
        return WriterOutput(text="New description.")

    for titles in (False, True):
        await versions.build_versions(a_post(), versions.chat_accounts(chat(X1, YT)), write=write, titles=titles, per_network=True)
    assert "## Title" not in briefs[False] and "## Title" in briefs[True]


def test_ai_never_sets_the_users_choices():
    copy = {"title": "T", "tags": ["a"], "privacy_status": "public", "made_for_kids": False, "board_id": "1"}
    settings = nt.apply_titles({}, [(YT, "youtube", None), (PIN, "pinterest", None)], copy)
    assert settings == {YT: {"title": "T", "tags": ["a"]}, PIN: {"title": "T"}}


async def test_run_one_post_hands_the_writers_title_to_the_versions(monkeypatch):
    from app.agents.graph.pipeline import post_runs

    seen = {}

    async def write_one(ctx, slug, brief, norm, index, guard):
        return {"success": True, "post_id": "p1", nt.TITLE_KEY: {"title": "T", "tags": []}}

    async def hook(ctx, slug, norm, result, *, title=None):
        seen.update(result=result, title=title)
        return result

    monkeypatch.setattr(post_runs, "_write_one_post", write_one)
    monkeypatch.setattr(post_runs, "add_network_versions", hook)
    monkeypatch.setattr(post_runs, "verbatim_parts", lambda norm: None)
    monkeypatch.setattr(post_runs, "keeps_whole", lambda state, norm: False)
    monkeypatch.setattr(post_runs, "apply_destination_account", lambda state, pid: None)
    monkeypatch.setattr(post_runs, "kept_words_note", lambda state, norm, result: result)
    await post_runs.run_one_post(FakeCtx(state={}), "s", "brief", SimpleNamespace(), 0)
    assert seen["title"] == {"title": "T", "tags": []}
    assert nt.TITLE_KEY not in seen["result"]


from tests.test_graph_edit_loop import _pinned_model_config  # noqa: E402,F401 — the edit loop's slug pin


def translation_state(main: str) -> dict:
    return {**chat(main), "mode": {"name": "Auto", "slug": "auto"},
            "posts": [{"id": "p1", "post": "How we cut our build time in half.", "model": "sonnet",
                       "social_connection_id": main}]}


async def test_a_translation_for_the_only_youtube_account_gets_a_title():
    from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
    from app.agents.graph.pipeline.edits import _run_edit_op
    from app.agents.graph.pipeline.schemas import EditOperation

    ctx = FakeCtx(translation_state(YT), responses=[
        '{"text": "Cómo redujimos el tiempo de compilación a la mitad.", "parts": null, '
        '"title": "Compilaciones el doble de rápidas", "tags": ["#compilación", "CI"]}'])
    op = EditOperation(post_id="p1", op="translate", instruction="translate", target_language="Spanish")
    assert (await _run_edit_op(ctx, op, 0))["kind"] == "created"
    assert '"title"' in ctx.run_calls[0]["node_input"] and '"tags"' in ctx.run_calls[0]["node_input"]
    await refresh_edited_versions(ctx)
    (key,) = [k for k in ctx.state if k.startswith("_pending_post:")]
    staged = ctx.state[key]
    assert staged["per_connection_settings"] == {YT: {"title": "Compilaciones el doble de rápidas",
                                                      "tags": ["compilación", "CI"]}}
    assert nt.TITLE_KEY not in staged


async def test_an_x_translation_is_asked_no_title_and_stays_without_settings():
    from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
    from app.agents.graph.pipeline.edits import _run_edit_op
    from app.agents.graph.pipeline.schemas import EditOperation

    ctx = FakeCtx(translation_state(X1), responses=['{"text": "Hola", "parts": null, "title": "T"}'])
    op = EditOperation(post_id="p1", op="translate", instruction="translate", target_language="Spanish")
    await _run_edit_op(ctx, op, 0)
    assert '"title"' not in ctx.run_calls[0]["node_input"]
    await refresh_edited_versions(ctx)
    (key,) = [k for k in ctx.state if k.startswith("_pending_post:")]
    assert "per_connection_settings" not in ctx.state[key] and nt.TITLE_KEY not in ctx.state[key]


def titled_state(language: str | None = "English") -> dict:
    from app.agents.tools.post_language import language_stamp

    text = "How we cut our build time in half."
    post = {"id": "p1", "post": text, "model": "sonnet", "social_connection_id": YT,
            "per_connection_settings": {YT: {"title": "Half the build time", "tags": ["ci"],
                                             "privacy_status": "unlisted"}},
            **(language_stamp(text, language) if language else {})}
    return {**chat(YT), "mode": {"name": "Auto", "slug": "auto"}, "posts": [post]}


async def _edit(state: dict, reply: str, op: str = "rewrite") -> dict:
    from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
    from app.agents.graph.pipeline.edits import _run_edit_op
    from app.agents.graph.pipeline.schemas import EditOperation

    ctx = FakeCtx(state, responses=[reply])
    await _run_edit_op(ctx, EditOperation(post_id="p1", op=op, instruction="edit it"), 0)
    assert '"title"' in ctx.run_calls[0]["node_input"]
    await refresh_edited_versions(ctx)
    return ctx.state["_pending_update:p1"]


async def test_an_edit_into_another_language_rewrites_the_title_and_restamps():
    from app.services.sessions.post_updates import merge_post_update
    from app.agents.tools.post_language import post_language

    update = await _edit(titled_state(), '{"text": "Redujimos a la mitad el tiempo de compilación.", '
                         '"parts": null, "language": "Spanish", "title": "Compilaciones al doble", "tags": ["CI"]}')
    assert update["per_connection_settings"][YT] == {"title": "Compilaciones al doble", "tags": ["CI"],
                                                     "privacy_status": "unlisted"}
    assert nt.TITLE_KEY not in update and nt.RETITLE_KEY not in update
    merged = merge_post_update(titled_state()["posts"][0], update, "now")
    assert post_language(merged) == "Spanish"


async def test_a_translating_edit_shows_the_writer_the_title_it_must_keep():
    from app.agents.graph.pipeline.edits import _run_edit_op
    from app.agents.graph.pipeline.schemas import EditOperation

    ctx = FakeCtx(titled_state(), responses=['{"text": "Hola.", "parts": null, "language": "Spanish"}'])
    await _run_edit_op(ctx, EditOperation(post_id="p1", op="rewrite", instruction="in Spanish"), 0)
    brief = ctx.run_calls[0]["node_input"]
    assert 'YouTube title: "Half the build time"; tags: ci' in brief and "come back word for word" in brief
    assert nt.kept_title_section(ctx.state, {**titled_state()["posts"][0], "per_connection_settings": {}}) == ""


async def test_an_edit_in_the_same_language_keeps_the_title():
    update = await _edit(titled_state(), '{"text": "We halved our build time.", "parts": null, '
                         '"language": "English", "title": "New title", "tags": ["new"]}', op="polish")
    assert "per_connection_settings" not in update and nt.TITLE_KEY not in update


async def test_an_edit_of_a_post_with_no_language_stamp_keeps_the_title():
    update = await _edit(titled_state(None), '{"text": "Redujimos el tiempo.", "parts": null, '
                         '"language": "Spanish", "title": "Nuevo"}')
    assert "per_connection_settings" not in update and nt.TITLE_KEY not in update


async def _retitle(state: dict, reply: str, asked: str):
    from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
    from app.agents.graph.pipeline.edits import _run_edit_op
    from app.agents.graph.pipeline.schemas import EditOperation

    ctx = FakeCtx(state, responses=[reply])
    op = EditOperation(post_id="p1", op="retitle", title_tags=asked, instruction="A shorter, punchier title")
    result = await _run_edit_op(ctx, op, 0)
    await refresh_edited_versions(ctx)
    return ctx, result


async def test_a_title_only_edit_replaces_the_title_and_keeps_text_and_tags():
    from app.services.sessions.post_updates import merge_post_update

    state = titled_state()
    ctx, result = await _retitle(state, '{"text": "", "parts": null, "title": "2x faster builds", "tags": ["x"]}',
                                 "title")
    assert result == {"success": True, "kind": "updated", "post_id": "p1"}
    brief = ctx.run_calls[0]["node_input"]
    assert "A shorter, punchier title" in brief and '"Half the build time"' in brief and '"tags"' not in brief
    update = ctx.state["_pending_update:p1"]
    assert update["content"] == "How we cut our build time in half."
    assert update["per_connection_settings"][YT] == {"title": "2x faster builds", "tags": ["ci"],
                                                     "privacy_status": "unlisted"}
    assert not {nt.TITLE_KEY, nt.RETITLE_KEY} & set(update)
    merged = merge_post_update(state["posts"][0], update, "now")
    assert merged["post"] == state["posts"][0]["post"]
    assert merged["per_connection_settings"][YT]["title"] == "2x faster builds"


async def test_a_tags_only_edit_keeps_the_title():
    _ctx, _ = await _retitle(titled_state(), '{"text": "", "parts": null, "title": "No", "tags": ["fast ci", "builds"]}',
                             "tags")
    settings = _ctx.state["_pending_update:p1"]["per_connection_settings"][YT]
    assert (settings["title"], settings["tags"]) == ("Half the build time", ["fast ci", "builds"])


async def test_a_title_edit_on_a_post_with_no_title_network_says_so():
    state = {**chat(X1), "mode": {"name": "Auto", "slug": "auto"},
             "posts": [{"id": "p1", "post": "Hello", "model": "sonnet", "social_connection_id": X1}]}
    ctx, result = await _retitle(state, '{"text": "", "title": "T"}', "title")
    assert result["success"] is False and "YouTube" in result["reason"] and not ctx.run_calls
    assert "_pending_update:p1" not in ctx.state
    assert result["failure_kind"] == NO_VERSION  # said as guidance, never "Failed:"


async def test_a_title_edit_with_no_title_network_reads_as_an_answer_not_a_failure(monkeypatch):
    async def same(state, text, *a, **k):
        return text

    monkeypatch.setattr(finalize, "localize_reply", same)
    for reason in (nt.no_title_reason(), "Pinterest takes no tags."):
        summary = {"updated": 0, "created": 0, "failed": 1, "failures": [reason], "guidance": [reason]}
        event = await finalize.edit_finalize_node(FakeCtx({"posts": []}), summary)
        message = event.message.parts[0].text
        assert "Failed" not in message and message[0].isupper()


async def test_a_text_edit_that_asks_for_a_new_title_replaces_it():
    from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
    from app.agents.graph.pipeline.edits import _run_edit_op
    from app.agents.graph.pipeline.schemas import EditOperation

    ctx = FakeCtx(titled_state(), responses=['{"text": "We halved our build time.", "parts": null, '
                                             '"language": "English", "title": "Halved", "tags": ["new"]}'])
    await _run_edit_op(ctx, EditOperation(post_id="p1", op="rewrite", title_tags="title",
                                          instruction="Shorter, and a new title"), 0)
    await refresh_edited_versions(ctx)
    settings = ctx.state["_pending_update:p1"]["per_connection_settings"][YT]
    assert (settings["title"], settings["tags"]) == ("Halved", ["ci"])


def test_planners_and_the_consultant_see_the_title():
    from app.agents.graph.summaries import build_posts_summary

    state = titled_state()
    for kwargs in ({"full_text": True}, {"every_part": True}, {}):
        assert 'YouTube title: "Half the build time"; tags: ci' in build_posts_summary(state, **kwargs)
    state["posts"][0]["per_connection_settings"] = {}
    assert "YouTube title: none yet; tags: none yet" in build_posts_summary(state, full_text=True)
    assert "title" not in build_posts_summary(translation_state(X1), full_text=True).lower().replace(
        "titles", "")

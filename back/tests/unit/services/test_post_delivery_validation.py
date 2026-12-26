"""`collect_part_issues` / `validate_effective_parts` — collect-then-raise.

The refactor's whole contract is that nothing visible changed: every web and
publish caller still gets the FIRST problem as an ``HTTPException`` with the same
status and the same ``detail`` byte for byte (those strings are frozen in
``tests/unit/contract/test_server_strings.py`` and surfaced verbatim by the FE),
while an agent can now ask for all of them at once.

DB-free: posts and connections are ``SimpleNamespace`` stand-ins, exactly as the
sibling media-preflight unit tests do it.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.post_delivery_validation import (
    MAX_PARTS,
    collect_part_issues,
    collect_structural_part_issues,
    validate_effective_parts,
)

CONNECTION_ID = "11111111-1111-1111-1111-111111111111"


def _conn(platform: str = "x", **kw) -> SimpleNamespace:
    base = dict(
        id=CONNECTION_ID,
        platform=platform,
        platform_username="acme",
        reply_permission=True,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _post(**kw) -> SimpleNamespace:
    base = dict(
        content="hello",
        segments=[],
        per_connection_settings={},
        social_connection_id=CONNECTION_ID,
        topic_tag=None,
        community_id=None,
        share_with_followers=True,
        is_ghost=False,
        is_thread=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_wrapper_raises_the_first_issue_verbatim() -> None:
    """No parts: same 400 and same detail the old raise-on-first code emitted."""
    with pytest.raises(HTTPException) as err:
        validate_effective_parts(_post(), _conn(), [])
    assert err.value.status_code == 400
    assert err.value.detail == "Post must contain at least one part"


def test_no_parts_stops_the_collector() -> None:
    """Every later check indexes ``parts`` — with none there is one issue only."""
    issues = collect_part_issues(_post(), _conn(), [])
    assert [(i.field, i.code) for i in issues] == [("parts", "no_parts")]


def test_too_many_parts_keeps_its_template() -> None:
    issues = collect_structural_part_issues(["x"] * (MAX_PARTS + 1))
    assert issues[0].code == "too_many_parts"
    assert issues[0].message == f"Multipart posts support at most {MAX_PARTS} parts"


def test_collector_reports_every_problem_in_the_old_raising_order() -> None:
    """All blocking problems; root URLs are permitted at their contextual price."""
    parts = ["$AAA $BBB http://example.com/a", "   "]
    post, conn = _post(), _conn("x")

    issues = collect_part_issues(post, conn, parts)
    assert [(i.field, i.code) for i in issues] == [
        ("parts[1].text", "empty_part"),
        ("parts[0].text", "too_many_cashtags"),
    ]

    with pytest.raises(HTTPException) as err:
        validate_effective_parts(post, conn, parts)
    assert err.value.detail == issues[0].message == (
        "Every multipart part must contain text"
    )


def test_multipart_unsupported_platform_keeps_its_detail() -> None:
    with pytest.raises(HTTPException) as err:
        validate_effective_parts(_post(), _conn("linkedin"), ["a", "b"])
    assert err.value.status_code == 400
    assert err.value.detail == "LinkedIn does not support multipart posts"


def test_threads_reply_permission_keeps_its_409() -> None:
    """The one non-400 issue: status travels on the Issue, not just the wrapper."""
    conn = _conn("threads", reply_permission=False)
    issues = collect_part_issues(_post(), conn, ["a", "b"])
    assert [(i.code, i.http_status) for i in issues] == [
        ("reply_permission_required", 409)
    ]
    with pytest.raises(HTTPException) as err:
        validate_effective_parts(_post(), conn, ["a", "b"])
    assert err.value.status_code == 409
    assert err.value.detail == "Reconnect @acme to publish multipart Threads posts"


def test_require_publish_permissions_false_drops_that_issue() -> None:
    """The scheduled publisher passes False and must get no reply-permission issue."""
    conn = _conn("threads", reply_permission=False)
    assert (
        collect_part_issues(
            _post(), conn, ["a", "b"], require_publish_permissions=False
        )
        == []
    )


def test_issue_dict_hides_the_http_status() -> None:
    """The MCP shape carries ``{field, code, message}`` and nothing else."""
    issue = collect_part_issues(_post(), _conn(), [])[0]
    assert issue.to_dict() == {
        "field": "parts",
        "code": "no_parts",
        "message": "Post must contain at least one part",
    }


LONG = " ".join(["word"] * 80)  # 399 characters as X counts them


def _x(verified_type, subscription_type) -> SimpleNamespace:
    return _conn("x", verified_type=verified_type, subscription_type=subscription_type)


def test_free_x_account_refuses_a_single_post_and_a_thread_part_over_280() -> None:
    """An account X told us is free is measured against 280."""
    free = _x("none", "None")
    assert [(i.field, i.code) for i in collect_part_issues(_post(), free, [LONG])] == [
        ("parts[0].text", "text_too_long")
    ]
    with pytest.raises(HTTPException) as err:
        validate_effective_parts(_post(), free, ["Hook", LONG])
    assert err.value.status_code == 400
    assert err.value.detail.startswith("X text exceeds 280 characters in part 2")
    assert collect_part_issues(_post(), free, ["a" * 280]) == []


@pytest.mark.parametrize(
    ("verified_type", "subscription_type"),
    [("blue", None), ("none", "Basic"), (None, "PremiumPlus"), ("none", None), (None, None)],
)
def test_premium_or_unread_x_account_passes_the_same_text(verified_type, subscription_type) -> None:
    account = _x(verified_type, subscription_type)
    assert collect_part_issues(_post(), account, ["Hook", LONG]) == []
    [issue] = collect_part_issues(_post(), account, ["a" * 25001])
    assert issue.message == "X text exceeds 25000 characters in part 1"


def test_linkedin_counts_utf16_units_against_3000() -> None:
    """LinkedIn's composer counts a math-bold letter 2 — 2,990 plain
    + 10 styled is 3,000 code points but 10 over."""
    styled = "a" * 2990 + "\U0001D400" * 10
    [issue] = collect_part_issues(_post(), _conn("linkedin"), [styled])
    assert (issue.code, issue.message) == ("text_too_long", "LinkedIn text exceeds 3000 characters in part 1")
    assert collect_part_issues(_post(), _conn("linkedin"), ["a" * 3000]) == []


def test_a_stand_in_without_account_fields_keeps_the_long_post_ceiling() -> None:
    """MCP's bare-platform check passes a connection with no verified/subscription field."""
    assert collect_part_issues(_post(), _conn("x"), [LONG]) == []


def test_a_refusal_names_the_first_comment_and_the_finisher_never_a_part_number() -> None:
    """QA: a Threads first comment over 500 was refused as "in part 2". The plan's
    texts carry each part's kind (``post_plan.delivery_texts``), so the message
    names where the text is."""
    from app.services.post_plan import KIND_COMMENT, KIND_FINISHER, PartText

    threads = _conn("threads")
    with pytest.raises(HTTPException) as err:
        validate_effective_parts(_post(), threads, [PartText("Hook"), PartText("c" * 501, KIND_COMMENT)])
    assert err.value.detail == "Threads text exceeds 500 characters in the first comment"

    issues = collect_part_issues(
        _post(), _conn("bluesky"),
        [PartText("Hook"), PartText("b" * 301), PartText("f" * 301, KIND_FINISHER), PartText("c" * 301, KIND_COMMENT)],
    )
    assert [i.message for i in issues] == [
        "Bluesky text exceeds 300 characters in part 2",
        "Bluesky text exceeds 300 characters in the finisher",
        "Bluesky text exceeds 300 characters in the first comment",
    ]
    assert [i.field for i in issues] == ["parts[1].text", "parts[2].text", "parts[3].text"]


def test_delivery_texts_keep_each_parts_kind() -> None:
    from app.services.post_plan import KIND_COMMENT, KIND_THREAD, PlannedPart, part_text

    texts = [part_text(PlannedPart("Hook", [])), part_text(PlannedPart("More", [], kind=KIND_COMMENT)), part_text(("x", []))]
    assert texts == ["Hook", "More", "x"]
    assert [t.kind for t in texts] == [KIND_THREAD, KIND_COMMENT, KIND_THREAD]


def test_new_provider_uses_its_declared_text_and_attachment_rules(monkeypatch):
    from app.services.networks.base import Capabilities, MediaRules, NetworkProvider, PostType, TextRules
    from app.services.networks.registry import PROVIDERS
    from app.services.networks.settings_models import NetworkSettings
    from app.services.posts.media_url_rules import _Candidate, _issues_for, _refuse_if_part_full

    class Example(NetworkProvider):
        platform = "example"
        label = "Example"
        text = TextRules("utf16", 3, max_links=0, max_hashtags=0)
        media = MediaRules(3, 3, 0, 0, False, image_mimes=frozenset({"image/png"}))
        capabilities = Capabilities()
        settings_model = NetworkSettings

        def post_types(self):
            return (PostType("album", "Album", True, ("image",), 2, min_items=2),)

    provider = Example()
    monkeypatch.setitem(PROVIDERS, provider.platform, provider)
    account = _conn(provider.platform)
    assert [i.code for i in collect_part_issues(_post(), account, ["🔥🔥 #tag https://a.co"])] == [
        "text_too_long", "too_many_links", "too_many_hashtags",
    ]
    _refuse_if_part_full([], "", 1, "example")
    image = _Candidate(mime_type="image/png")
    video = _Candidate("video", "video/mp4")
    assert [i.code for i in _issues_for("example", [video], "")] == ["unsupported_media_set"]
    for items, expected in [([], "media_required"), ([image], "too_few_media"), ([image] * 3, "too_many_media")]:
        assert expected in [i.code for i in provider.post_media_issues(_post(), account, [items])]
    assert provider.post_media_issues(_post(), account, [[image, image]]) == []


def test_facebook_checks_the_account_permission_only_for_delivery():
    account = _conn("facebook", granted_scopes="pages_manage_posts")
    assert collect_part_issues(_post(), account, ["one"]) == []
    assert collect_part_issues(_post(), account, ["one", "two"], require_publish_permissions=False) == []
    from app.services.post_plan import KIND_COMMENT, PartText
    comment, = collect_part_issues(_post(), account, ["one", PartText("comment", KIND_COMMENT)])
    assert comment.fields["capability"] == "first_comment"
    reply, = collect_part_issues(_post(reply_to_platform_post_id="comment-id"), account, ["reply"])
    assert reply.fields["capability"] == "replies"
    issue, = collect_part_issues(_post(), account, ["one", "two"])
    assert (issue.code, issue.fields["capability"], issue.fields["capability_state"]) == (
        "capability_unsupported", "thread", "needs_reconnect",
    )


def test_telegram_utf16_is_checked_before_delivery():
    assert collect_part_issues(_post(), _conn("telegram"), ["🔥" * 2048]) == []
    issue, = collect_part_issues(_post(), _conn("telegram"), ["🔥" * 2049])
    assert (issue.field, issue.code) == ("parts[0].text", "text_too_long")


@pytest.mark.parametrize("platform,permissions", [
    ("facebook", {"granted_scopes": "pages_manage_posts"}),
    ("threads", {"reply_permission": False}),
])
def test_reminder_reply_checks_the_content_without_requiring_send_permission(platform, permissions):
    post = _post(reply_to_platform_post_id="reply-id")
    account = _conn(platform, **permissions)
    assert collect_part_issues(post, account, ["ok"], require_publish_permissions=False) == []
    assert collect_part_issues(post, account, ["ok"])
    assert collect_part_issues(post, account, ["one", "two"], require_publish_permissions=False)[0].code == "reply_multipart"


def test_provider_default_album_and_gif_match_account_specific_rules(monkeypatch):
    from app.mcp.platform_rules_ops import _media
    from app.services.networks.base import Capabilities, MediaRules, NetworkProvider, TextRules
    from app.services.networks.registry import PROVIDERS
    from app.services.networks.settings_models import NetworkSettings
    from app.services.posts.media_url_rules import _Candidate

    class Albums(NetworkProvider):
        platform = "albums"
        label = "Albums"
        media = MediaRules(4, 4, 1, 1, False, image_mimes=frozenset({"image/png"}))
        text = TextRules("code_points", 80)
        capabilities = Capabilities()
        settings_model = NetworkSettings

        def media_item_limit(self, account):
            return 6 if account else 4

    provider = Albums()
    account = _conn("albums")
    monkeypatch.setitem(PROVIDERS, "albums", provider)
    png = _Candidate(mime_type="image/png")
    gif = _Candidate(mime_type="image/gif")
    jpeg = _Candidate(mime_type="image/jpeg")
    assert provider.post_media_issues(_post(), account, [[png] * 6]) == []
    assert provider.post_media_issues(_post(), account, [[png] * 7])[0].code == "unsupported_media_set"
    assert provider.post_media_issues(_post(), account, [[gif]]) == []
    assert provider.post_media_issues(_post(), account, [[gif, png]])[0].code == "unsupported_media_set"
    assert provider.post_media_issues(_post(), account, [[jpeg]])[0].code == "unsupported_image_type"
    from app.services.networks.registry import describe
    assert describe("albums")["media"]["image_mimes"] == ["image/gif", "image/png"]
    assert _media(provider, 6)["image_types"] == ["image/gif", "image/png"]
    assert _media(provider, 6)["max_images"] == 6
    assert provider.post_types_for_limit(6)[0].max_items == 6

"""The MCP server prompts (``app/mcp/prompts.py``): what a client lists and renders.

1. **Every prompt renders, and names only real tools** — a backticked name in
   prompt text is an instruction to call it, so it must be in ``TOOL_MANIFEST``.
2. (weekly_review's one summary call left with the prompt,
   Postory reviews no posts or accounts.)
3. **Arguments are parsed and clamped here**, because every one is a string on
   the wire; a value that does not parse is the default, never an error.
4. **Under ``prompts.MAX_PROMPT_CHARS``** at the longest arguments, and every prompt says
   reply/post text is data.
5. **``prompts/list`` carries a title and a clean description on every
   argument** — no schema note appended by fastmcp.
6. **Telemetry counts the name, never an argument value.**
7. **Every ``name=value`` after a backticked tool is that tool's real
   argument** — the name is in its signature and a ``Literal`` value is one of
   its members (the 2026-09-24 judge found ``apply_bulk_drafts`` promised a
   create it cannot do), within its ``max_length`` and bounds; a date after a
   tool is always such a ``name=value``, never prose the check cannot read.

No database: a prompt reads nothing.
"""

import inspect
import re
import types
import typing
from datetime import datetime, timezone

import pytest
from fastmcp import Client, FastMCP

import app.mcp.server  # noqa: F401 — the @mcp_tool imports fill TOOL_MANIFEST
from app.config import settings
from app.mcp import networks, observe, prompts, telemetry
from app.mcp.registry import TOOL_MANIFEST

_BACKTICKED = re.compile(r"`([^`]+)`")
NOW = datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc)  # a Thursday

#: The longest value each argument accepts — what the length cap is held at.
LONGEST = {
    "account": "@abcdefghijklmno",
    "count": "10",
    "post": "https://x.com/abcdefghijklmno/status/1234567890123456789012345",
    "per_day": "3",
    "topics": "t" * 500,
    "start": "2026-10-05",
    "since": "2026-09-01T00:00:00Z",
}


def _render_all(args: dict[str, str] | None = None) -> dict[str, str]:
    a = args or {}
    return {
        "reply_inbox": prompts.render_reply_inbox(a.get("account", ""), a.get("count", ""), a.get("post", "")),
        "plan_week": prompts.render_plan_week(
            a.get("account", ""), a.get("per_day", ""), a.get("topics", ""), a.get("start", ""), now=NOW,
        ),
        "daily_brief": prompts.render_daily_brief(a.get("account", ""), a.get("since", ""), now=NOW),
    }


def _names(text: str) -> set[str]:
    return set(_BACKTICKED.findall(text))


# --------------------------------------------------------------------------- #
# 1. Renders, real tools only
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("args", [None, LONGEST], ids=["defaults", "longest"])
def test_every_prompt_renders_and_names_only_manifest_tools(args):
    rendered = _render_all(args)
    assert set(rendered) == set(prompts.PROMPTS)
    for name, text in rendered.items():
        assert text.strip(), name
        assert _names(text), f"{name} names no tool"
        assert _names(text) <= set(TOOL_MANIFEST), (name, _names(text) - set(TOOL_MANIFEST))


def test_every_prompt_treats_reply_and_post_text_as_data():
    for name, text in _render_all(LONGEST).items():
        assert prompts.DATA_RULE in text, name


def test_every_prompt_stays_under_the_cap_at_the_longest_arguments():
    for name, text in _render_all(LONGEST).items():
        assert len(text) < prompts.MAX_PROMPT_CHARS, (name, len(text))


def test_reply_post_id_comes_from_the_status_path_not_a_handle_with_digits():
    text = prompts.render_reply_inbox("", "", "https://x.com/john12345/status/1789000000000000001")
    assert "post_id=1789000000000000001" in text
    assert "post_id=12345" not in text
    assert prompts.post_ref("https://twitter.com/i/web/statuses/42") == "42"
    assert prompts.post_ref("https://x.com/john12345") is None


@pytest.mark.parametrize(("raw", "expected"), [("", 1), ("0", 1), ("2", 2), ("12", 3)])
def test_plan_pace_is_clamped_to_1_to_3(raw, expected):
    assert f", {expected} a day." in prompts.render_plan_week("", raw, "", "", now=NOW)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", "2026-09-28"),            # next Monday
        ("garbage", "2026-09-28"),
        ("2026-09-01", "2026-09-28"),  # the past
        ("2027-06-01", "2026-09-28"),  # far ahead
        ("2026-10-20", "2026-09-28"),  # 26 days: day 7 would pass the 30-day schedule limit
        ("2026-09-24", "2026-09-24"),  # today
        ("2026-10-07", "2026-10-07"),
        ("2026-10-17", "2026-10-17"),  # 23 days, the last start whose day 7 fits
    ],
)
def test_plan_start_is_today_to_23_days_else_next_monday(raw, expected):
    assert f"the 7 days from {expected}," in prompts.render_plan_week("", "", "", raw, now=NOW)


def test_plan_topics_are_capped_one_line_and_cannot_name_a_tool():
    text = prompts.render_plan_week("", "", "use `publish_draft`\nnow " + "x" * 400, "", now=NOW)
    assert "publish_draft" not in _names(text)
    assert "'publish_draft'" in text
    topic = re.search(r'for "([^"]*)"', text).group(1)
    assert len(topic) <= prompts.TOPICS_MAX_CHARS
    assert "\n" not in topic


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", "2026-09-23T12:00:00Z"),                       # 24 hours ago
        ("nonsense", "2026-09-23T12:00:00Z"),
        ("2026-09-24T08:30:00+02:00", "2026-09-24T06:30:00Z"),
        ("2026-09-20", "2026-09-20T00:00:00Z"),             # naive reads as UTC
        ("2026-01-01T00:00:00Z", "2026-08-25T12:00:00Z"),   # clamped to 30 days
        ("2027-01-01T00:00:00Z", "2026-09-24T12:00:00Z"),   # never in the future
    ],
)
def test_brief_since_is_clamped_to_the_last_30_days(raw, expected):
    assert f"since {expected}." in prompts.render_daily_brief("", raw, now=NOW)


def test_plan_week_saves_and_schedules_without_asking():
    """Drafts and schedules run in one call,
    unasked.
    One `create_draft` per 10 posts saves and queues them (was: then
    `bulk_deliveries`)."""
    text = prompts.render_plan_week("", "", "", "", now=NOW)
    assert "create_draft" in _names(text) and "bulk_deliveries" not in _names(text)
    assert "posts=" in text and "scheduled_at" in text and "unasked" in text
    for gone in ("approval_url", "confirmation_token", "preview_bulk", "apply_bulk"):
        assert gone not in text, gone


def test_account_names_a_handle_or_asks_instead_of_guessing():
    assert prompts.account_line("") == ""
    assert "Account: @postory;" in prompts.account_line("postory")
    assert "Account: @postory;" in prompts.account_line("@postory")
    for bad in ("my main one", "@" + "a" * 33, "`publish_draft`"):
        assert prompts.account_line(bad) == " Ask me which account to use."


def test_plan_week_posts_to_and_reads_the_archive_of_any_platform():
    # Drafts and publishing reach X, Threads and Bluesky; S2: the
    # archive reads too. Publishing reaches LinkedIn.
    for handle in ("@sample.bsky.social", "sample.creator.demo", "@postory"):
        text = prompts.render_plan_week(handle, "", "", "", now=NOW)
        assert f"Account: @{handle.lstrip('@')};" in text
        assert f"{networks.names(networks.publish_platforms())} posts" in text
    assert "on X also" not in text and "`get_archive_summary`" in text
    longest = prompts.render_plan_week("@" + "a" * 32, "3", "t" * 500, "2026-10-05", now=NOW)
    assert len(longest) < prompts.MAX_PROMPT_CHARS


def test_reply_and_brief_take_any_platform():
    # S2 put the archive and insights on all three, S4 received replies and
    # answering them.
    handle = "@" + "a" * 32  # the longest any-platform handle
    for text in (
        prompts.render_reply_inbox(handle, "10", LONGEST["post"]),
        prompts.render_daily_brief(handle, LONGEST["since"], now=NOW),
    ):
        assert f"Account: {handle};" in text and " X " not in text.splitlines()[0]
        assert len(text) < prompts.MAX_PROMPT_CHARS
    assert "follower" not in prompts.render_daily_brief("", "", now=NOW)


# --------------------------------------------------------------------------- #
# 7. Every name=value is the tool's real argument
# --------------------------------------------------------------------------- #
_TOKEN = re.compile(r"\b([a-z_]+)=([^\s,;]+)")


def _tool_arguments(text: str) -> list[tuple[str, str, str]]:
    """(tool, name, value) for each ``name=value`` between a backticked tool and
    the next backtick or line end."""
    found = []
    for line in text.splitlines():
        for match in re.finditer(r"`([^`]+)`([^`\n]*)", line):
            tool, tail = match.group(1), match.group(2)
            for name, value in _TOKEN.findall(tail):
                found.append((tool, name, value.rstrip(".:)")))
    return found


def _limits(hint: object) -> dict:
    """``max_length`` / ``ge`` / ``le`` of an ``Annotated`` hint, at any depth."""
    found: dict = {}
    if typing.get_origin(hint) is typing.Annotated:
        for meta in typing.get_args(hint)[1:]:
            for item in (meta, *getattr(meta, "metadata", ())):
                for key, attr in (("max_length", "max_length"), ("ge", "ge"), ("le", "le")):
                    if getattr(item, attr, None) is not None:
                        found[key] = getattr(item, attr)
        hint = typing.get_args(hint)[0]
    for arg in typing.get_args(hint):
        found = {**_limits(arg), **found}
    return found


def _check_value(tool: str, name: str, value: str, hint: object) -> None:
    limits = _limits(hint)
    if "max_length" in limits:
        assert len(value) <= limits["max_length"], (
            f"`{tool}` {name}={value} is longer than its max_length {limits['max_length']}"
        )
    if value.isdigit():
        assert limits.get("ge", 0) <= int(value) <= limits.get("le", int(value)), (tool, name, value)
    is_union = typing.get_origin(hint) in (typing.Union, types.UnionType)
    options = typing.get_args(hint) if is_union else (hint,)
    for option in options:
        while typing.get_origin(option) is typing.Annotated:
            option = typing.get_args(option)[0]
        if typing.get_origin(option) in (typing.Union, types.UnionType):
            if any(a is not type(None) for a in typing.get_args(option)):
                option = next(a for a in typing.get_args(option) if a is not type(None))
        if option is type(None):
            continue
        if typing.get_origin(option) is typing.Literal:
            if value in typing.get_args(option):
                return
        elif option is bool:
            if value in ("true", "false"):
                return
        elif option is int:
            if value.isdigit():
                return
        elif option is None:
            raise AssertionError(f"`{tool}` {name} has no annotation")
        else:
            return  # str, datetime and the rest: any text the tool parses itself
    raise AssertionError(f"`{tool}` {name}={value} is not a value {hint!r} accepts")


@pytest.mark.parametrize("args", [None, LONGEST], ids=["defaults", "longest"])
def test_every_argument_after_a_tool_is_in_its_real_signature(args):
    checked = 0
    for prompt, text in _render_all(args).items():
        for tool, name, value in _tool_arguments(text):
            fn = TOOL_MANIFEST[tool].fn
            params = inspect.signature(fn).parameters
            assert name in params, f"{prompt}: `{tool}` has no argument {name}"
            hints = typing.get_type_hints(inspect.unwrap(fn), include_extras=True)
            _check_value(tool, name, value, hints.get(name))
            checked += 1
    assert checked >= 8, checked  # the parser found the prompts' arguments (three prompts; 1.8.2 dropped two start_import mode=update, 12-02 weekly_review's days=)


_ISO = re.compile(r"\d{4}-\d\d-\d\d[T\d:.+Z-]*")


@pytest.mark.parametrize("args", [None, LONGEST], ids=["defaults", "longest"])
def test_every_date_after_a_tool_is_a_checked_argument(args):
    """A date in prose ("for <instant> to <instant>") escapes the check above;
    The weekly_review (gone 12-02) sent the summary such a pair."""
    for prompt, text in _render_all(args).items():
        for line in text.splitlines():
            for match in re.finditer(r"`[^`]+`([^`\n]*)", line):
                tail = match.group(1)
                for iso in _ISO.finditer(tail):
                    assert re.search(r"[a-z_]+=$", tail[: iso.start()]), (prompt, line)


# --------------------------------------------------------------------------- #
# 5. What a client lists and renders
# --------------------------------------------------------------------------- #
def _probe(middleware: list | None = None) -> FastMCP:
    server = FastMCP("probe", middleware=middleware or [])
    prompts.register_prompts(server)
    return server


async def test_prompts_list_carries_titles_and_every_argument_description():
    async with Client(_probe()) as client:
        listed = {p.name: p for p in await client.list_prompts()}
    assert list(listed) == list(prompts.PROMPTS)
    for name, (_fn, title, description) in prompts.PROMPTS.items():
        prompt = listed[name]
        assert prompt.title == title
        assert prompt.description == description
        assert prompt.arguments, name
        for arg in prompt.arguments:
            assert arg.description, (name, arg.name)
            assert "JSON schema" not in arg.description, (name, arg.name)
            assert not arg.required, (name, arg.name)


async def test_a_rendered_prompt_uses_the_defaults_and_the_arguments_it_is_given():
    async with Client(_probe()) as client:
        bare = await client.get_prompt("reply_inbox")
        given = await client.get_prompt("reply_inbox", {"count": "2", "account": "@postory"})
    assert "limit=5" in bare.messages[0].content.text
    text = given.messages[0].content.text
    assert "limit=2" in text and "Account: @postory;" in text


async def test_the_shipped_server_lists_the_four_prompts():
    listed = await app.mcp.server.mcp.list_prompts()
    assert {p.name for p in listed} == set(prompts.PROMPTS)


# --------------------------------------------------------------------------- #
# 6. Telemetry — the name, never the arguments
# --------------------------------------------------------------------------- #
async def test_prompt_get_is_counted_by_name_without_argument_values(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(telemetry, "prompt_get", lambda **kw: seen.append(kw))
    async with Client(_probe([observe.McpTelemetryMiddleware()])) as client:
        await client.get_prompt("plan_week", {"topics": "secret-topic-4711", "account": "@someone"})
        with pytest.raises(Exception):
            await client.get_prompt("no_such_prompt")
    assert [(e["prompt"], e["is_error"]) for e in seen] == [("plan_week", False), ("no_such_prompt", True)]
    assert "secret-topic-4711" not in repr(seen) and "someone" not in repr(seen)



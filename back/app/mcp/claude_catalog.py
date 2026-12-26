"""What Claude's directory connector is not offered: anything that spends credits or changes a plan (:data:`MONEY_TOOLS`,
an X post that costs credits, a read's refresh), AI image, video and voice generation, and whatever drafts a
job for one (the video tools; Elements, the examples' prompts and the picture and video skills,
the directory refused an edit for them on 12-23). The Connectors of Postory's own chat go too:
one adds any MCP server, and several are AI picture, clip and song makers.

Claude's Software Directory Policy (4.B) and its review criteria list
"Generate images, video, or audio through AI models" as unsupported
(https://claude.com/docs/connectors/building/review-criteria,
https://support.claude.com/en/articles/13145358). OpenAI has no such rule. So
Claude's connector, which claude.ai web, Claude Desktop and the Claude mobile
apps share, is served the catalog without :data:`HIDDEN`, and every other
client keeps the full one (the golden manifest, ``test_tool_manifest``).

**Who gets it.** The address, nothing else:
the same server at ``/mcp/claude`` (``oauth_policy.DIRECTORY_PATH``, marked per
request by ``resource_paths``) is the URL of Claude's directory listing and serves
this catalog to whatever calls it. ``/mcp`` serves every client the full catalog,
Claude added as a custom connector included. No token claim,
redirect host or client name decides it, and nothing reads an account.
:func:`request_is_claude` and ``auth.resolve_caller`` read the address
(:func:`directory_request`). Nothing served there tells the user to add another server of ours: the directory refuses
that, so the pointer at a custom connector we asked for on 12-11 is gone.

**Where it holds.** One per-client catalog path, the card host's:

* ``tools/list`` leaves the hidden tools out and serves the descriptions that
  point at them, or at generation, without those words (:data:`NO_IMAGE_GENERATION`, rewritten
  like ``card_host.NO_CARD``; ``card_host.CardHostMiddleware``), and
  ``generate_post``, ``set_default_models`` and ``save_skill`` without their image and video arguments
  (:data:`NO_IMAGE_FIELDS`; one sent is refused);
* the skill tools know writing skills alone there, no picture or video skill and not the built-in Video Director
  (``skill_ops``);
* ``resources/list`` and ``resources/templates/list`` leave out the generation card, which only the hidden tools
  draw (:func:`hidden_card`; a read of its URI still answers);
* a call by name (a hidden tool is still callable) is refused before the body,
  before the rate bucket, and audited (``guard.run_guarded``: :func:`refusal`);
* the media card's empty state offers no generation (``widgets.widget_result``
  ``image_generation=False``, from ``result_middleware``).

The instructions (``server.MCP_INSTRUCTIONS``), the prompts and the media
card's resource description name no image generation for any client, so they
need no Claude variant; ``test_claude_catalog`` holds that. The card's HTML is
one file for every client: its image states draw only an image tool's answer,
which Claude's connector never gets.
``/api/v1`` keeps the image routes: parity is MCP against
``/api/v1`` for the same client family, and an API key is no Claude connector.
"""

from __future__ import annotations

import re
from typing import Optional

from app.edition_doc import sold_doc
from app.edition_text import sold
from app.mcp.errors import Denied

#: The video tools, refused in their own words. ``edit_video`` makes no AI video, but its pending
#: answer is followed by ``get_video_generation``, which Claude's connector is not served.
VIDEO_TOOLS: frozenset[str] = frozenset({"generate_video", "get_video_generation", "edit_video", "upscale_video", "change_video"})
#: An Element is a character, place or prop an AI video is written around.
ELEMENT_TOOLS: frozenset[str] = frozenset({"list_elements", "save_element", "delete_element"})
#: Postory's chat reads these services; an AI app connects to them itself. ``custom`` is any MCP server.
CONNECTOR_TOOLS: frozenset[str] = frozenset({
    "list_tool_connectors", "get_tool_connector_link", "update_tool_connector", "disconnect_tool_connector",
    "list_tool_connector_activity",
})
#: What spends credits or changes a plan: Postory's own AI writing, the account data refresh, feeds (they draft with
#: AI on their own), the writing profile's refresh and the renewals. The directory asks the user's approval of every
#: payment at the moment it happens, and a balance or a schedule is no approval (the refusal of 12-25), while
#: Postory asks for none on top of the user's ask. So nothing served there pays.
MONEY_TOOLS: frozenset[str] = frozenset({
    "set_renewal", "generate_post", "list_generation_options", "format_post", "read_video", "refresh_voice_profile",
    "start_import", "preflight_import", "cancel_import", "get_import_run", "list_import_runs", "update_import_settings",
    "create_feed", "update_feed", "check_feed", "preview_feed", "list_feeds", "get_feed", "delete_feed",
    "get_generation",
    # What repeats or answers on its own, later: on X such a post can cost credits when it goes.
    "set_repeat", "set_auto_plug",
})
#: The tools Claude's connector is not served, and refused by name. ``list_examples`` hands out the prompts AI
#: pictures and videos were made from.
HIDDEN: frozenset[str] = (frozenset({"generate_image", "get_image_generation", "generate_voice", "list_examples"})
                          | VIDEO_TOOLS | ELEMENT_TOOLS | CONNECTOR_TOOLS | MONEY_TOOLS)

#: tool → ((the words that point at a hidden tool, the words served instead), …).
#: Matched with any whitespace between words, like ``card_host.NO_CARD``;
#: ``test_claude_catalog`` holds each to be in its description exactly once.
NO_IMAGE_GENERATION: dict[str, tuple[tuple[str, str], ...]] = {
    # Claude never calls a tool it is not served, so a refusal's hint never reaches it: the served words say
    # where AI images and video are made. Our own app is what the directory lets a listing name.
    "create_draft": (
        ("library files, a video or `generate_image` image made: `asset_ids`;", "library files: `asset_ids`;"),
        ("opens an upload card) and media of parts 2+.",
         "opens an upload card) and media of parts 2+. AI images and video are made in Postory's own app, not here."),
        (" (no AI charge; Postory's AI: `generate_post`)", ""),
    ),
    "attach_media_from_url": (("(`asset_id`), for an AI image or video to use.", "(`asset_id`)."),),
    "attach_media_from_chat": ((
        ", for a file to make an AI image or video from, change or upscale: each `attached` has the `asset_id` those "
        "tools take.", ": each `attached` has its `asset_id`.",
    ),),
    # Writing skills alone (``skill_ops``).
    "list_skills": (
        ("The user's skills (saved instructions):", "The user's writing skills (saved writing instructions):"),
        ("`kind` (general: all; image, video: only those), ", ""),
        (sold_doc("`built_in`: Postory's own, read-only: `video-director`, how to make an avatar, a place, a script "
                  "and a UGC, ad or other video here, step by step. "), ""),
        ("`always` (on all work of its kind)", "`always` (on all writing)"),
        (sold_doc(" To have Postory write with one, when the user asks: `generate_post` `skills`[$, paid$]."), ""),
    ),
    "save_skill": (
        ("Create or change a skill:", "Create or change a writing skill:"),
        ("`kind` default general; ", ""),
        ("`always` true: applied to all work of its kind", "`always` true: applied to all writing"),
    ),
    "put_image_on_background": (
        ("an Element's slug (theirs: `list_elements` category brand), ", ""),
    ),
    "save_video_frame": ((
        "Temporary by default: its `asset.id` is an image of the next generation (a `start_image`, a "
        "`reference_images` item) for a day, never in the library. `keep` true (or a `folder`) saves it to the media "
        "library: only when the user wants the file, or it goes on a post or an element.",
        "`keep` true (or a `folder`) saves it to the media library: when the user wants the file, or it goes on a "
        "post; else it is only shown, and gone within a day.",
    ),),
    # Only the text model is chosen there: the others make what this connector is not served.
    "set_default_models": (
        ("Switch the AI models Postory uses for this user when none is named: `text` (writes posts), `image`, `video`,",
         "Switch the AI model Postory writes posts with for this user when none is named (`text`),"),
        ('"use GPT Image for my pictures", "switch my video model to HappyWan"', '"write my posts with Claude Opus"'),
    ),
    # Nothing served there pays (:data:`MONEY_TOOLS`): no read refreshes, no X post that costs credits goes.
    "get_archive_summary": ((
        sold_doc("A refresh (`start_import`, or a read of stale data) costs `refresh_price` credits."),
        "Nothing here refreshes it: newer items appear once the user refreshes the account in Postory.",
    ),),
    "get_draft": ((" (`set_repeat`, `set_auto_plug`)", ""),),
    "get_draft_media": ((" A video's speech: `read_video` (`asset_id`).", ""),),
    "get_me": ((" (`set_renewal` cancels or resumes the plan or space)", ""),),
    "get_performance_summary": ((
        sold_doc("Posts data over an hour old is refreshed first[$$] (`freshness` says) unless "
                 "`refresh=false` (saved data only); replies are read free (a refresh does not fetch them)."),
        "This reads Postory's saved data; `freshness` says how old it is.",
    ),),
    "get_replies_to_answer": (
        (sold_doc("**Freshness.** Data under an hour old is read free; older, this call refreshes the account "
                  "first[$$]; `freshness` says what happened[$ and what it cost$] "
                  "(`refreshed.credits_charged`, or `refreshing` while it runs). `refresh=false` reads saved data only."),
         "**Freshness.** This reads Postory's saved data; `freshness` says how old it is."),
        ("it previews and prices first,", "it previews first,"),
    ),
    "get_voice_profile": ((
        sold_doc("Never rebuilds the profile: `refresh_voice_profile` does[$,$], when the user asks. "
                 "Data over an hour old is refreshed first[$$] (`freshness` says); `refresh=false` "
                 "reads saved data only."),
        "This reads Postory's saved data; `freshness` says how old it is.",
    ),),
    "list_posts": ((
        sold_doc("Data over an hour old is refreshed first[$$], stated in freshness; refresh=false "
                 "reads saved data only."),
        "This reads saved data; freshness says how old it is.",
    ),),
    "list_received_replies": ((
        sold_doc("Data over an hour old is refreshed first[$$]; refresh=false reads saved data only. "
                 "freshness says what it cost."),
        "This reads saved data; freshness says how old it is.",
    ),),
    "search_posts": ((
        sold_doc("Data under an hour old is read free; older, the account is refreshed first[$$], "
                 "stated in `freshness`. `refresh=false` reads saved data only."),
        "This searches saved data; `freshness` says how old it is.",
    ),),
    "schedule_draft": ((
        sold_doc("Postory publishes it then and notifies the user.[$ `credits`, if any, are charged then. "
                 "`credits_outlook`: credits cannot cover every delivery. `covered` are; cheaper later posts may "
                 "still go out. `buy_url`, where one can buy, tops up.$]"),
        sold_doc("Postory publishes it then and notifies the user.[$ An X post that would cost credits (a link in its "
                 "first post, or past the plan's X posts) is refused here: the user sends it from Postory's app.$]"),
    ),),
    "bulk_deliveries": (
        (sold_doc("[$If the balance cannot cover every delivery that passes, nothing is queued: `credit_limit` with "
                  "`credits_needed`, `affordable` and `buy_url`. $]"),
         sold_doc("[$An X post that would cost credits is refused: the user sends it from Postory's app. $]")),
        (sold_doc("Postory publishes each queued post at its time and notifies the user[$; `credits`, "
                  "`credits_outlook`: as on `schedule_draft`$]."),
         "Postory publishes each queued post at its time and notifies the user."),
    ),
    "list_scheduled": ((
        sold_doc("[$`credits_outlook` (first page): as on `schedule_draft`. Credit-held rows carry "
                 "`held_for_credits: true`; queue each `held_for_credits.deliveries` pair again; offer `buy_url`.$]"),
        sold_doc("[$Credit-held rows carry `held_for_credits: true`: the user queues them again in Postory's app.$]"),
    ),),
    "preflight_publish": ((
        "Check a draft for publishing NOW",
        sold_doc("[$An X post that would cost credits (a link in its first post, or past the plan's X posts) is "
                 "refused here: the user sends it from Postory's app. $]Check a draft for publishing NOW"),
    ),),
}

#: tool → the arguments Claude's connector is not served (still refused by name in the call:
#: ``tools_generation.generate_post``, ``model_defaults.run_set``).
NO_IMAGE_FIELDS: dict[str, tuple[str, ...]] = {
    "set_default_models": ("image", "video"), "save_skill": ("kind",),
    # A read never refreshes there (``auto_refresh``), so it takes no ``refresh``.
    "get_performance_summary": ("refresh",), "get_replies_to_answer": ("refresh",), "get_voice_profile": ("refresh",),
    "list_posts": ("refresh",), "list_received_replies": ("refresh",), "search_posts": ("refresh",),
}

#: ``server.MCP_INSTRUCTIONS``' words about what is not served there, and what is served instead.
DIRECTORY_INSTRUCTIONS: tuple[tuple[str, str], ...] = (
    (sold_doc("Reads refresh data >1 h old[$$], stated."),
     sold_doc("Reads give saved data and say how old.[$ Nothing here spends money or credits or changes the plan.$]")),
    (sold_doc(" `generate_post`[$ (paid)$]: only when asked that Postory write."), ""),
)

#: The words a read that would refresh says there instead (``auto_refresh.annotate``).
STALE_READ = (
    "Nothing here refreshes it, so this is the archive as of its last refresh: anything newer is not in it. Tell the "
    "user when the data was last refreshed; they refresh the account in Postory's app."
)

REFUSAL_CODE = "not_offered_in_claude"


def hidden_card(name: Optional[str]) -> bool:
    """Whether the listed resource ``name`` (``widget_<card>``, ``…_stale``) is a card only hidden tools draw."""
    from app.mcp.widgets import WIDGETS

    return any(name in (f"widget_{card}", f"widget_{card}_stale") and set(spec.tools) <= HIDDEN
               for card, spec in WIDGETS.items())


def _pattern(words: str) -> re.Pattern[str]:
    return re.compile(r"\s+".join(re.escape(word) for word in words.split()))


def rewrite(text: Optional[str], pairs: tuple[tuple[str, str], ...]) -> Optional[str]:
    """``text`` with each pair's first words replaced by its second, once."""
    if not text:
        return text
    for words, served in pairs:
        text = _pattern(words).sub(served, text, count=1)
    return text


def without_fields(schema: Optional[dict], fields: tuple[str, ...]) -> Optional[dict]:
    """``schema`` (an ``inputSchema``) without ``fields``, and without a ``$defs`` entry only they used."""
    import json

    if not schema or not fields:
        return schema
    out = {**schema, "properties": {k: v for k, v in (schema.get("properties") or {}).items() if k not in fields}}
    if "required" in schema:
        out["required"] = [k for k in schema["required"] if k not in fields]
    if defs := schema.get("$defs"):
        rest = json.dumps({k: v for k, v in out.items() if k != "$defs"})
        out["$defs"] = {name: d for name, d in defs.items() if f"#/$defs/{name}\"" in rest}
        if not out["$defs"]:
            out.pop("$defs")
    return out


def directory_request() -> bool:
    """Whether this request came by the directory listing's address, ``/mcp/claude``
    (``oauth_policy.DIRECTORY_PATH``, marked by ``resource_paths``)."""
    from app.mcp.oauth_policy import DIRECTORY_SCOPE_KEY

    try:
        from fastmcp.server.dependencies import get_http_request

        return bool(get_http_request().scope.get(DIRECTORY_SCOPE_KEY))
    except Exception:  # noqa: BLE001 — no HTTP request: not the directory address
        return False


def request_is_claude() -> bool:
    """Whether this request is served Claude's directory catalog: it came by ``/mcp/claude``."""
    return directory_request()


def paid_send_refusal() -> Denied:
    """An X delivery that would cost credits, asked for at the listing's address."""
    return Denied(
        sold("Postory sends nothing that costs credits from Claude, and this post would.",
             "Postory does not send this from Claude."),
        code=REFUSAL_CODE,
        hint=sold("On X a link in the first post, or a post past the plan's X posts, costs credits: put the link in a "
                  "later part or in a comment under the post, or the user publishes it from Postory's app. Without a "
                  "plan every post costs credits.", "The user publishes it from Postory's app."),
    )


def refusal(tool: str) -> Denied:
    """A hidden tool called by name from Claude's connector."""
    if tool in MONEY_TOOLS:
        return Denied("Postory does not offer this in Claude: nothing here spends credits or changes a plan.",
                      code=REFUSAL_CODE, tool=tool, hint="The user does it in Postory's own app.")
    if tool in ELEMENT_TOOLS | CONNECTOR_TOOLS or tool == "list_examples":
        what = ("Elements" if tool in ELEMENT_TOOLS else
                "its Connectors" if tool in CONNECTOR_TOOLS else "its examples")
        return Denied(f"Postory does not offer {what} in Claude.", code=REFUSAL_CODE, tool=tool,
                      hint="The user opens them in Postory's own app.")
    what, one = (("video", "a video") if tool in VIDEO_TOOLS else
                 ("voice", "an MP3 or WAV") if tool == "generate_voice" else ("image", "an image"))
    return Denied(
        f"Postory does not offer AI {what} generation in Claude.",
        code=REFUSAL_CODE,
        tool=tool,
        hint=(
            f"Add {one} the user has instead: from this chat (`attach_media_from_chat`), "
            "the media library (`attach_media_from_library`) or a link (`attach_media_from_url`)."
        ),
    )


__all__ = [
    "CONNECTOR_TOOLS",
    "ELEMENT_TOOLS",
    "DIRECTORY_INSTRUCTIONS",
    "HIDDEN",
    "MONEY_TOOLS",
    "NO_IMAGE_FIELDS",
    "NO_IMAGE_GENERATION",
    "REFUSAL_CODE",
    "VIDEO_TOOLS",
    "STALE_READ",
    "paid_send_refusal",
    "refusal",
    "directory_request",
    "request_is_claude",
    "rewrite",
]

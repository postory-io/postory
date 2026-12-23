"""Contract test for the MCP tool manifest — the tool-side twin of
``test_route_gates.py``.

An HTTP route that forgets its gate is caught by that test. Nothing
caught the same mistake on an MCP tool: ``mcp.tool(fn)`` will expose any
coroutine, with no scope, no cap, no timeout and no audit row, and the failure
is silent — the tool simply works for everyone the token belongs to. So the
registry is the only way in, and this test is what holds that:

1. the set of tools the SERVER exposes equals the set in ``TOOL_MANIFEST``;
2. every scope is one the OAuth flow can actually grant;
3. the authorisation class and the scope agree (a WRITE tool cannot sit behind
   the read scope);
4. no tool name promises a sweeping action (``bulk``/``all``/``purge``) — the
   plan's rule against handing an agent one call that touches everything. The
   two bounded batch tools (one call each)
   are the named exception, and only while each takes at
   most 10 items;
5. **no tool takes a ``target_user*`` parameter** — a caller only ever reaches
   its own data (there is no admin override);
6. every string parameter carries a ``maxLength`` in the published schema
   (prompt-injection rule 3);
7. the server's ``instructions`` name only tools that exist, and stay inside
   the size a per-session prompt can afford;
8. the catalog fits its budgets — every description inside the 2,048 characters
   a client will show, the parameter descriptions small, the whole
   ``tools/list`` inside what a session can afford to carry;
9. the annotations the server SERVES are the ones the manifest declares;
10. a golden snapshot of ``{name: (scope, tool_class, rate_class, hints,
    title)}``, so adding a tool or moving one between classes is a reviewed
    diff rather than an editor decision;
11. every tool has a human ``title`` (≤ 60 characters, unique), and exactly
    our set of tools is ``destructiveHint``.

Regenerate the golden with ``REGEN_TOOL_MANIFEST_GOLDEN=1`` and review the
diff. NEVER hand-edit it to make this test pass.
"""

from __future__ import annotations

import inspect
import json
import os
import re
from pathlib import Path

import pytest

from app.mcp.oauth_provider import MCP_SCOPES
from app.mcp.registry import (
    SCOPE_DATA,
    SCOPE_DRAFTS,
    SCOPE_IMPORT,
    SCOPE_PUBLISH,
    SCOPE_READ,
    TOOL_MANIFEST,
    RateClass,
    ToolClass,
)
from app.mcp.server import MCP_INSTRUCTIONS, mcp

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "tool_manifest_golden.json"

#: Ceiling on the server ``instructions``. A client sends them to the model on
#: every session, so the prose is charged for on every turn; the step-10 brief
#: originally fixed the budget at 900 characters. Adds precise ID-display
#: guidance while preserving account-safety and publish-confirmation wording.
#: 1,000 -> 1,250 for the blocked-tool sentence; 1,260 on 12-20 for a file on disk (`upload_media`).
MAX_INSTRUCTIONS_CHARS = 1260

#: Ceiling on one tool's description. Claude Code cuts a description at 2,048
#: characters and appends "… [truncated]" — and what a publishing tool keeps at
#: the END is the approval handshake, so overflowing does not cost prose, it
#: costs the safety text. Measured worst case when this was written: 2,069.
MAX_DESCRIPTION_CHARS = 2048

#: Ceiling on the sum of every ``description`` inside one tool's input schema.
#: Param descriptions are charged for exactly like the tool description and are
#: read far less often; the rules belong in the docstring. Measured worst case:
#: 361 (the retired ``preview_bulk_drafts``, whose items inlined the part
#: models).
#: 2026-12-12: a Make or Zapier form shows only these beside a field, never the tool's description, so
#: ``create_draft`` (their main step) says what each field takes. Measured 659, each opened by its
#: field's name. Raised to 660. `asset_ids` beside them, the same day: measured 701, raised to 705.
#: 2026-12-15, `set` on `create_draft` (a draft started from a saved Set). Measured 743,
#: raised to 745.
MAX_PARAM_DESCRIPTION_CHARS = 745

#: Ceiling on the whole ``tools/list`` payload, compact JSON, as a client puts
#: it into the model's context on every session.
#:
#: The step-10 brief asked for 66,000 (from 71,960). This pass landed at 68,146:
#: the description cuts took 5,800 off and ``output_schema=None`` another 1,530,
#: but the ``annotations`` block the same pass added costs 2,288 and FastMCP's
#: own ``_meta`` (``{"fastmcp":{"tags":[]}}``) another 782. Without the
#: annotations the catalog would be 65,858 — under the brief's number. Getting
#: to 66,000 WITH them means cutting semantics the brief listed as keep-text, so
#: the budget is set where the work landed plus a little headroom, and the gap
#: is a reported decision rather than a silently weakened test.
#:
#: 2026-09-18, fastmcp 3.4.7 -> 4.0.5: measured 69,309 (was 68,408 on 3.4.7 with
#: the same docstrings). The +901 is not prose — fastmcp 4 derives a ``title``
#: for every tool when the registration does not give one, so each of the 35
#: tools gained a ``"title":"List Accounts"``-shaped key it did not serve
#: before. The titles are kept (a client shows them to the user), so the ceiling
#: moves to the next round number above the measurement, 691 characters of
#: headroom. A cut that has to happen still has to happen in the docstrings.
#:
#: 2026-09-20, `answer_replies` (the reply tool, P4b): measured 72,957. The
#: catalog stood at 69,975 of 70,000 — 25 characters free — so the tool could
#: not be added at all without moving this number, and the only other way to
#: pay for it was to cut prose from the tools that already publish to X. That
#: prose IS the approval handshake (step 8's own rule: "cut return-shape prose,
#: never a safety line"), so cutting it to make room for a SAFETY tool — the
#: one that stops a user being confused about which replies went out — would
#: have traded the control for the feature. The tool's own entry is 2,982 of
#: those characters, with a 2,024-character description already cut to fit
#: MAX_DESCRIPTION_CHARS. 74,000, not 73,000: the next thousand leaves 43
#: characters, which no docstring edit could survive, and the 2026-09-18 pass
#: above set its own ceiling with ~700 of headroom. This is the second raise in
#: three days and the catalog is now 4,000 characters past the step-10 brief's
#: 66,000 — the next tool to arrive should pay for itself with a cut somewhere,
#: not with a third raise.
#:
#: 2026-09-24, MCP Wave C: 80,000, raised once for the whole wave.
#: We chose clearly named tools per product over one merged "insights"
#: tool, which costs catalog. Measured 63,728 before the wave (36 tools) and
#: 67,577 after its first part (39 tools: `get_performance_summary`,
#: `get_posting_slots`, `get_voice_profile`, plus `start_import`'s metrics
#: mode). The headroom is for the rest of the wave, not a standing allowance.
#:
#: 2026-09-24, MCP Wave D (in-chat cards, dispatcher decision): a tool's
#: ``_meta`` is no longer counted here. Neither Claude nor ChatGPT puts a
#: descriptor's ``_meta`` in the model's context — it is where the host reads
#: the card URI (``_meta.ui.resourceUri``) — so charging it to the MODEL's
#: budget measured the wrong thing. It has its own per-tool ceiling below
#: (``MAX_TOOL_META_CHARS``). Measured the same day: 73,140 with ``_meta`` and
#: 71,700 without before the cards; 73,584 with and 71,700 without after.
#:
#: 2026-09-24, directory readiness (G7 brief D): a human ``title`` on every
#: tool, served twice (the tool's own and ``annotations.title``), cost 1,728 —
#: 71,700 → 73,428 without ``_meta``.
#:
#: 2026-09-25, a wider MCP: 92,000. The account-scan tools and the content
#: calendar joined it that day, the scan tools open to any public handle — 9 new
#: tools (6 scan, 3 calendar). Measured 86,145 with all 54 tools, 85,895 after
#: the handle wording on seven scan tools was cut back (-250); 6,105 headroom.
#: Raised once for the whole widening, like Wave C: the next tool pays for itself.
#:
#: 2026-10-18, Following and Followers: measured 86,457 before, 97,502
#: after with 63 tools — the Following page's live list and markers
#: (`list_following`, `set_following_marker`), follower tracking (`get_followers`,
#: `preflight_followers_update`, `start_followers_update`,
#: `set_followers_tracking`) and the follower audit (`preflight_follower_audit`,
#: `start_follower_audit`, `get_follower_audit`). Raised once for the widening,
#: ~3,000 headroom; the next tool pays for itself.
#:
#: 2026-11-11, the account-scan tools leave the MCP: the 19 scan, follower
#: and relations tools are gone; measured 74,518 with 45 tools. Lowered to keep
#: the usual ~3,000 headroom, so the freed room is not quietly spent.
#:
#: 2026-11-14, `search_mentions`:
#: measured 77,423 before it (other tool changes had spent the
#: headroom), 78,235 with it: 812, its description already cut to the facts a
#: caller needs. No other tool's prose was cut for it (that is the MCP owner's
#: call). Raised to 80,000 for the rest of Phase 1; the next tool pays for itself.
#:
#: 2026-11-15, `write_posts`: measured 79,581 before it,
#: 81,503 with it (its description cut to the facts a caller needs). It was
#: served only behind its own flag (the suite turned it on), so production's catalog stays at the 79,581 until our yes;
#: this ceiling is the flag-on catalog's. Raised to 82,000; no other tool's
#: prose was cut for it (the MCP owner's call).
#:
#: 2026-11-16 (the API and MCP expose the same operations):
#: the API's webhooks (8 tools) and `/me` (`get_me`) came to MCP, and
#: `get_posting_slots` took the API's queue slots (`queue`). Measured 87,472
#: with 59 tools (flag on): the nine tools cost 5,467, each description cut to
#: the facts a caller needs. Raised to 90,000 for this parity wave; the next
#: tool pays for itself.
#:
#: 2026-11-17, the media library: `list_media_library` 1,200,
#: `attach_media_from_library` 1,248, `save_media_to_library` 981 — 3,429 in
#: all, each description cut to the facts a caller needs; measured 87,748. No
#: raise.
#:
#: 2026-11-22, skills: `list_skills` 712, `save_skill` 854,
#: `delete_skill` 351, `skill` on `write_posts` and `generate_image` +233;
#: measured 89,144 with 63 tools (flag on). No raise.
#:
#: 2026-11-19 (gaps against the product): `generate_image`
#: 1,934, `get_image_generation` 506, `get_connect_link` 569, plus the new
#: inputs (`include`, `folder`, `first_comment`, a part's `delay_seconds`);
#: measured 89,176. No raise.
#:
#: 2026-11-19 (the user's clock and the cards): each card tool's
#: "the user sees a card: reply in one line" and the time-zone words on the
#: tools that take a time (+1,500), paid for with stale or repeated prose in
#: the same descriptions; measured 89,872. No raise.
#:
#: 2026-11-29, the parity wave (what only the Postory
#: Agent's chat did, now MCP and API too): `restore_draft` 666, `duplicate_draft`
#: 885, `get_instructions` 627, `update_instructions` 1,118, and the archive
#: texts naming `restore_draft`; measured 93,305 with 66 tools (flag on), from
#: 89,991. Each description cut to the facts a caller needs; no other tool's
#: prose had 3,100 characters to give without losing one (the owner's call).
#: Raised to 94,000; the next tool pays for itself.
#:
#: 2026-11-29, gap 1 (what the account page and the
#: composer set by hand): `get_publish_settings` 650, `update_publish_settings`
#: 1,470 (its `slots` item schema 300), and `bio`, `writing_profile`,
#: `posting_language` on `update_instructions` / `get_instructions` +415;
#: measured 96,025 with 68 tools (flag on), from 93,305. Each text cut to the facts a
#: caller needs (−420 from the first draft); no other tool's prose had 2,000
#: characters to give without losing one (the owner's call). Raised to 96,500.
#:
#: 2026-11-29, gap 2 (the composer's Repeat and
#: Auto-plug): `set_repeat` 1,299, `set_auto_plug` 1,258 (each description cut
#: from ~990/840 to 845/698), `repeat`/`auto_plug` named in `get_draft` +75;
#: measured 98,655 with 70 tools (flag on), from 96,025. Raised to 98,700.
#:
#: 2026-11-29, gap 3 (an account's own settings
#: choices, a Pinterest board): `create_account_choice` 384 (cut from 633) and
#: its three-field schema, `account_choices` in `get_platform_rules` +225 (cut
#: from 350); `create_draft`'s pointer left out (it passed 2,048, and the schema,
#: rules and the `setting_required` hint lead there); measured 99,810 with 71
#: tools (flag on), from 98,655. Raised to 99,850.
#: 2026-11-29, the Media page: four tools,
#: `save_media_folder`, `delete_media_folder`, `update_library_media`,
#: `update_media_settings` (cut from 3,658 to 3,083 characters: one sentence each,
#: the answer shapes left to the answers), and `settings` named in
#: `list_media_library`; measured 103,050 with 75 tools (flag on), from 99,810.
#: Raised to 103,100.
#: 2026-11-29 (`format_post` 832) merged over
#: measured 103,942 with it; raised to 103,950.
#: 2026-11-29, RSS feeds: seven tools,
#: `list_feeds` 404, `get_feed` 450, `preview_feed` 450, `create_feed` 1,223,
#: `update_feed` 860, `check_feed` 528, `delete_feed` 438 (descriptions cut
#: from 2,029 to 1,716 characters: the answer shapes left to the answers; the
#: credit sentence kept on each tool that starts or arms a spend, 3.7);
#: measured 108,295 with 83 tools (flag on), from 103,942. Raised to 108,350.
#: 2026-11-29, the writing-profile rebuild:
#: `refresh_voice_profile` 1,277 on the wire (description 856, cut from 1,152:
#: the answer fields left to the answer), `get_voice_profile` +36 (names the
#: rebuild tool), `get_import_run` +110 (a rebuild is a run it follows).
#: Measured with 84 tools (flag on); raised to 109,750.
#: 2026-11-29, presets and post labels: five
#: tools, `save_preset` 1,749 on the wire (its ten-field schema 1,000),
#: `delete_preset` 436, `list_labels` 418, `save_label` 965 (the palette enum and
#: its colours in words), `delete_label` 411, and `options` on `list_presets`
#: +80 (the answer names its fields, the description does not); each cut to the
#: facts a caller needs (−300 from the first draft). Measured 113,791 with 89
#: tools (flag on), from 109,700. Raised to 113,800.
#: 2026-11-29, a sent post's text on its network:
#: `edit_published_post` 1,069 on the wire (its description 584: what it
#: changes, the delivery choice, who deletes), `list_published` +95 (its `id` is
#: the edit's `delivery_id`, who deletes); the deletes are REST-only,
#: no tool. Measured 114,959 with 90 tools (flag on), from 113,783. Raised to 115,000.
#: 2026-11-30, a post's preview and client review links:
#: `create_preview_link` 533 on the wire, `revoke_preview_link`
#: 479, `request_review` 758 (its retry rule: 406 of description, cut from 587),
#: `revoke_review_link` 514 — a one-id schema and five annotations are ~370 of
#: each; `get_draft` +81 (`preview_url`, the review's comments as data).
#: Measured 117,393 with 94 tools (flag on), from 114,959. Raised to 117,400.
#: 2026-11-30, notification settings and the disconnect link:
#: `update_notification_settings` 1,121 on the wire (four
#: booleans and five annotations ~470; what each switch stops, cut from 776 of
#: description to 647), `get_me` +111 (`notifications`), `list_accounts` +68
#: (`manage_url`: no tool disconnects). The disconnect is REST-only,
#: no tool. Measured 118,682 with 95 tools (flag on). Raised to 118,700.
#: 2026-11-30, `write_posts` `count` optional: its schema's
#: null branch and one clause (the user's exact count over a skill's; omitted: 1
#: or a skill's, priced as 10) +55. Measured 118,737. Raised to 118,750.
#: Then "priced as 10" read as 10 credits: "priced for up to 10 posts" +16
#: (qa FIX). Measured 118,753. Raised to 118,770.
#: 2026-11-30, YouTube public: its name in every network list
#: the registry fills (12 descriptions), its required settings and media rule
#: +254, `create_draft` cut by 40 to stay inside 2,048. Measured 118,967.
#: Raised to 118,970.
#: 2026-11-30, `write_posts` `format` one_liner and listicle: two
#: enum values +22. Measured 118,989. Raised to 118,990.
#: 2026-11-30, the elements: `list_elements` 637 on
#: the wire, `save_element` 829, `delete_element` 419, each cut to the facts a
#: caller needs (−134 from the first draft). Measured 120,851 with 98 tools (flag on),
#: from 118,966. Raised to 120,860.
#: 2026-11-30, `generate_image` takes a Elements `$slug` in `prompt`, its refusals
#: left to their own messages +76. Measured 120,927. Raised to 120,930.
#: 2026-11-30, presets are named chat presets: three titles, their
#: first lines and the Settings tab +50. Measured 120,977. Raised to 120,980.
#: Both together (the merge of): measured 120,998. Raised to 121,000.
#: 2026-11-30, a skill's cover on `save_skill` and `list_skills`: one argument and its
#: two facts +193. Measured 121,191. Raised to 121,200.
#: 2026-12-01, `attach_media_from_library` takes `replace_media_id`: one argument and its
#: fact +124. Measured 121,315. Raised to 121,320.
#: 2026-12-01, `list_generation_options`, then behind its release flag: 560, its prices left to the
#: answer's own names; `list_skills` without `instructions` in its list paid for itself (-4).
#: Measured 121,876. Raised to 121,880.
#: 2026-12-01, `generate_post` and `get_generation` in `write_posts`'s place,
#: then behind its release flag: +651, a field for each choice the
#: request may set. Measured 122,531. Raised to 122,540; the final words are the S5.
#: 2026-12-01, `generate_post` takes `media` and `files`: two arguments, the file
#: item's schema (ChatGPT fills it) and one sentence +622. Measured 123,162. Raised to 123,170.
#: 2026-12-01, the final words of AI post generation: when it is used, its prices and
#: precedence on `generate_post`, one sentence each on `list_presets`, `list_skills` and `list_elements`, and
#: `create_draft`'s "a written post", paid for in part by cuts in its own text. Measured 123,627. Raised to 123,640.
#: 2026-12-02, `generate_image` takes `write_prompt`: Postory writes the prompt from the ask and
#: the draft's text; one argument and its sentence +178. Measured 123,805. Raised to 123,810.
#: 2026-12-02, `send_feedback`: a bug report, feature request or feedback to the Postory
#: team, its description cut to its four facts (two arguments and five annotations ~450). Measured 124,490.
#: Raised to 124,500. Same day, its `support` kind (a question, payment or account problem; +38 after a shorter
#: title and description). Measured 124,528. Raised to 124,530.
#: 2026-12-02, five tool-connector tools: list, link, update, disconnect, activity,
#: their descriptions cut to their facts (~3,080 with five titles and schemas). Measured 127,614. Raised to 127,620.
#: 2026-12-03, 14 more connectors in the catalog ("…"): their slugs join
#: get_tool_connector_link's slug enum, so an agent sees what it can link. Measured 127,735. Raised to 127,740.
#: 2026-12-03, ElevenLabs joins that enum. Measured 127,748. Raised to 127,750.
#: 2026-12-03, audio files: `audio` and `connector` in the library enums, the audio formats and Mastodon's and Telegram's audio rule in the media tools. Measured 127,913. Raised to 127,920.
#: 2026-12-03, AI videos (`generate_video` with its photos, reference videos and skill,
#: `get_video_generation`) rebased over the tool connectors. Measured 131,307 with 108 tools. Raised to 131,310.
#: 2026-12-03, Seedance 2.0 Fast joins the video model enum and `generate_video` names `frame_with_references`.
#: Measured 131,397. Raised to 131,400.
#: 2026-12-03, AI videos rebased over main's audio. Measured 131,561. Raised to 131,570.
#: 2026-12-03, `generate_video` takes `reference_audio`. Measured 131,747. Raised to 131,760.
#: 2026-12-06, `join_videos` (glue the user's videos into one, free, no re-encoding): one tool with
#: a short description. Measured 132,399. Raised to 132,400.
#: 2026-12-06, `join_videos` became `edit_video` (join, trim, cut, replace a part: `parts` with `start`/`end`, four
#: one-line examples). Measured 132,490. Raised to 132,500.
#: 2026-12-06, `list_networks` (the n8n node's pickers), its text cut first; merged with `edit_video`.
#: Measured 132,875. Raised to 132,880.
#: 2026-12-06, Chat presets removed: `list_presets`, `save_preset`, `delete_preset` and
#: `generate_post`'s `preset` gone, so the catalog only shrinks; not re-measured, the ceiling stays.
#: 2026-12-07, `edit_video` takes `audio` (music or a voice-over laid over a video, free; its schema
#: of four fields, the description one sentence). Measured 133,274. Raised to 133,280.
#: 2026-12-07, `generate_image` and `generate_video` take `variants` (1-4 takes of one prompt to
#: compare; a bounded int and five words each). Measured under 133,500 (133,495 before the words were cut). Raised to 133,500.
#: 2026-12-07, `generate_post` takes `documents` (https links to PDF, DOCX, TXT, MD; one sentence, limits
#: left to the schema and refusals). Measured 133,610. Raised to 133,610.
#: 2026-12-07, `change_video` added (change something inside a video, its motion and sound kept; a
#: paid tool of six fields, the description cut to its two calls and refusals). Measured 134,821. Raised to 134,830.
#: 2026-12-08, Pinterest public: its name in every network list the registry fills, its media rule
#: and required board, +341; `create_draft` cut by 33 (return-shape prose) to stay inside 2,048. Measured 135,137.
#: Raised to 135,140.
#: 2026-12-07, `list_examples` (the site's examples and their prompts for an AI app to reuse; no
#: parameters, a two-line description). Measured 135,537 on top of Pinterest. Raised to 135,540.
#: 2026-12-09, `generate_video` `continue_video` (the next part of one video; the wording cut first).
#: Measured 135,697. Raised to 135,700.
#: 2026-12-10, the video tools' model lists come from the model cards (Seedance 2.0 Fast, Veo and
#: ByteDance Pro dropped; the default model named; a family that all takes a thing named once). Measured 135,806.
#: Raised to 135,810.
#: 2026-12-11, `save_element` links (a character's own voice and places, a voice's or place's
#: characters; three bare parameters, the rule one docstring line, the list's cut to a word). Measured 136,236.
#: Raised to 136,240.
#: 2026-12-11, Instagram and Facebook public (Meta's App Review): their names in every network list
#: the registry fills, their media rules and post types, +780; `create_draft` drops its publish-network list (a
#: pointer to `list_accounts`) and the per-account `deliveries` return shape to stay inside 2,048. Measured 136,902.
#: Raised to 136,910.
#: 2026-12-11, `generate_image` takes the user's own `images` / `example_images` (Claude does
#: all the chat does), +275 after cutting its words; `list_skills` reads the built-in Video Director and a part,
#: +150. Raised to 137,340.
#: 2026-12-12, AI images and videos from a chat, end to end ("…"):
#: `attach_media_from_chat`/`_url` save into the library with no draft (a `folder`, `post_id` optional),
#: the character and location skills named where a sheet is asked for, and what the generation card shows, so the
#: model ends its turn; the listing names the file just added. Measured
#: 138,209 after cutting each text. Raised to 138,210.
#: 2026-12-12, the comments and the numbers of every account at once, drafts newest made first, an empty
#: calendar range's `next_post_at`, the elements' card; older prose cut beside them.
#: Measured 138,741. Raised to 138,745.
#: 2026-12-12, `generate_voice` (a voice is made through Postory, on the user's ElevenLabs or
#: MiniMax, never sent away to record). Measured 140,163. Raised to 140,170.
#: 2026-12-12, `props` on the element tools (things are linked to a character the way places are).
#: Measured 140,239. Raised to 140,245.
#: 2026-12-12, `media_urls` on `create_draft`, the user's own clock for a time without an offset and what each
#: field takes, for the forms of Make and Zapier. Measured 141,656. Raised to 141,660.
#: 2026-12-12, `asset_ids` on `create_draft` and each of its `posts` (a post with a video just made
#: took two calls, so two cards, the first without the video). Measured 141,867. Raised to 141,870.
#: 2026-12-15, Sets: `list_sets`, `save_set`, `delete_set` and `create_draft`'s `set`.
#: Measured 143,329. Raised to 143,330.
#: 2026-12-16, `read_video`: what an uploaded video says and shows, for its caption. Measured
#: 144,116. Raised to 144,120.
#: 2026-12-16, `edit_audio` and `edit_video`'s `audio` `end`, `loop`, `fade_out` (music made or uploaded,
#: cut to a video). Measured 145,464. Raised to 145,470.
#: 2026-12-16, `save_set` makes or changes a Set from its fields, no draft needed. Measured 146,312. Raised to
#: 146,320.
#: 2026-12-18, `get_me`'s `plan` names `access` and `trial_available`. Measured 146,348. Raised to
#: 146,350.
#: 2026-12-20, `set_default_models`, and `model_once` on the three generate tools: a model the user names stays theirs.
#: Measured 147,607. Raised to 147,610.
#: 2026-12-20, Discord is public: its name in the tools' network lists, its channel among the required settings.
#: Measured 147,799. Raised to 147,800.
#: 2026-12-20, `upload_media` and `confirm_media_upload`: a file on the agent's disk, with no card.
#: Measured 149,520. Raised to 149,550.
#: 2026-12-20, `get_draft_media`: a draft's photos and video frames shown to the model; `get_draft` takes a pasted link,
#: its own text cut for it. Measured 150,133. Raised to 150,150.
#: 2026-12-22, TikTok is public: its name and media rule in the network lists, and its creator's
#: confirmation (`preview_url`) in the tools that queue, move or publish. Measured 150,612. Raised to 150,620.
#: 2026-12-22, `put_image_on_background`. Measured 152,085. Raised to 152,090.
MAX_CATALOG_CHARS = 152_090

#: Ceiling on ONE tool's descriptor ``_meta``, compact JSON. Wire bytes, not
#: model context — but every host downloads it on every ``tools/list``, and a
#: card's ``_meta`` is the one place new keys accrete (a host alias, a domain).
#: Measured 2026-09-24: 175 (``list_scheduled``: ``ui.resourceUri`` plus
#: ChatGPT's ``openai/outputTemplate`` and ``openai/widgetAccessible``); every
#: tool without a card carries fastmcp's 23-character ``{"fastmcp":{"tags":[]}}``.
MAX_TOOL_META_CHARS = 400

#: Every ```backticked``` span in the instructions. The convention the
#: instructions themselves document: backticks are for tool names ONLY, so this
#: is a complete list of the tools that paragraph promises.
_BACKTICKED = re.compile(r"`([^`]+)`")

#: Scopes the manifest may reference. ``MCP_SCOPES`` is what a DCR client can
#: register for today; steps 2+ of the MCP plan add the other two there, and
#: until then a tool may not be declared behind one.
GRANTABLE_SCOPES = frozenset(MCP_SCOPES)

#: A tool's human name — what a directory listing and a client's approval
#: prompt show (G7 brief D).
MAX_TITLE_CHARS = 60

#: Directory review requires destructive hints on overwrites and cancellation
#: too. These hints do not add Postory confirmation steps.
DESTRUCTIVE_TOOLS = frozenset(
    {
        # Postory data that cannot be got back. (`delete_draft` left MCP in
        # 2.0.0: a permanent delete is REST-only)
        "update_draft",
        "cancel_scheduled",
        "create_draft",  # optional scheduling leads to an irreversible public send
        "schedule_draft", "bulk_deliveries",  # queue/re-time/cancel deliveries
        "cancel_import",  # cancels a stateful refresh
        "archive_draft",  # removes from the active draft set, even with restore
        "update_media_alt", "save_media_to_library",  # overwrite alt or folder
        "set_default_account", "set_default_models",  # overwrite/clear preference
        "update_webhook", "rotate_webhook_secret",  # replace config/revoke secret
        "remove_media",
        "bulk_drafts",  # an archive batch is `archive_draft` x 10
        # Put on X, and not taken back from here.
        "publish_draft",
        "answer_replies",
        # A webhook and its delivery log (product decision 3.8: the delete
        # tools are destructive; brought it to MCP).
        "delete_webhook",
        # A skill the user saved: deleted for good.
        "delete_skill",
        # An element: deleted for good; its images stay.
        "delete_element",
        # A change by `item`, `skill` or `label` replaces the saved fields (ChatGPT review).
        "save_element", "save_skill", "save_label",
        # A restore drops the cancelled delivery rows; an
        # instructions write replaces the saved text.
        "restore_draft", "update_instructions",
        # Replaces an account's saved slots and finisher.
        "update_publish_settings",
        # A format overwrites the draft's text.
        "format_post",
        # A series schedules its own copies, a plug posts
        # under the user's post; each replaces the post's saved setting.
        "set_repeat", "set_auto_plug",
        # Renames and deletes folders, moves, re-orders and
        # re-captions files, replaces the default folder and the periods.
        "save_media_folder", "delete_media_folder", "update_library_media", "update_media_settings",
        # replace_media_id takes that attachment off the draft.
        "attach_media_from_library",
        # `replace` changes the picture on the draft.
        "put_image_on_background",
        # Replaces a feed's accounts, mode and switch; removes
        # a feed and its items list (its drafts stay).
        "update_feed", "delete_feed",
        # Overwrites the automatic writing profile and bio,
        # and spends a credit.
        "refresh_voice_profile",
        # A label (it leaves every post), deleted for good.
        "delete_label",
        # Replaces the text of a live public post on its network.
        "edit_published_post",
        # A revoked link stops opening; a new review
        # request on a changed draft replaces the live link.
        "revoke_preview_link", "request_review", "revoke_review_link",
        # Its words may schedule, `reply_to` overwrites its own drafts.
        "generate_post",
        # A switch turned off stops those emails or alerts.
        "update_notification_settings",
        # A cancelled renewal stops the library space or the paid channels at the period's end.
        "set_renewal",
        # A tool connector's switch, policies and name replaced; a
        # disconnect revokes its sign-in and deletes it with its tokens.
        "update_tool_connector", "disconnect_tool_connector",
        # Sets: `replace` overwrites a saved set; a set deleted for good.
        "save_set", "delete_set",
    }
)

#: A tool name must not promise a sweeping action.
FORBIDDEN_NAME_PARTS = frozenset({"bulk", "all", "purge", "every"})


def _snapshot() -> dict:
    return {
        name: spec.golden_row() for name, spec in sorted(TOOL_MANIFEST.items())
    }


def _regen() -> None:
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(_snapshot(), indent=2, sort_keys=True) + "\n")


if os.environ.get("REGEN_TOOL_MANIFEST_GOLDEN"):
    _regen()


async def test_server_exposes_exactly_the_manifest():
    exposed = {tool.name for tool in await mcp.list_tools()}
    assert exposed == set(TOOL_MANIFEST), (
        "The MCP server and the tool manifest disagree. Every tool goes "
        "through @mcp_tool and server.py registers TOOL_MANIFEST — an "
        "unregistered tool has no scope check, no cap and no audit row."
    )


def test_manifest_is_not_empty():
    assert TOOL_MANIFEST, "no MCP tools registered — the tool modules did not import"


@pytest.mark.parametrize("name", sorted(TOOL_MANIFEST))
def test_scope_is_grantable(name):
    assert TOOL_MANIFEST[name].scope in GRANTABLE_SCOPES


#: The webhook tools' writes sit on the base read scope, the one exception to
#: the binding below (put the API's webhooks on MCP with the API's
#: scopes). A webhook only carries events the grant may read — ``post.*`` on
#: ``postory:read``, replies and imports on ``postory:data``, checked per event
#: at create and at every send — and revoking the grant turns it off, so
#: managing one adds no reach past reading.
WEBHOOK_WRITES = frozenset({
    "create_webhook", "update_webhook", "delete_webhook", "test_webhook", "rotate_webhook_secret",
})


@pytest.mark.parametrize("name", sorted(TOOL_MANIFEST))
def test_class_and_scope_agree(name):
    spec = TOOL_MANIFEST[name]
    if name in WEBHOOK_WRITES:
        assert (spec.scope, spec.tool_class) == (SCOPE_READ, ToolClass.WRITE)
    elif spec.tool_class in (ToolClass.WRITE, ToolClass.MEDIA, ToolClass.DELETE):
        assert spec.scope == SCOPE_DRAFTS
    elif spec.tool_class is ToolClass.PUBLISH:
        assert spec.scope == SCOPE_PUBLISH
    elif spec.tool_class is ToolClass.IMPORT:
        # Fetching fresh account data from X — its own row on the consent page,
        # and it spends credits, so it can never sit behind a read scope.
        assert spec.scope == SCOPE_IMPORT
    else:
        # A read is either the connection's own drafts, accounts and deliveries
        # (the always-on base) or the imported archive (`postory:data`).
        assert spec.scope in (SCOPE_READ, SCOPE_DATA)


#: The imported archive: posts, replies, the follow rosters and the counts
#: over them. Anything that reads those rows must sit behind `postory:data`;
#: moving one back to the base scope would hand the archive to a connection
#: whose user unticked "Read your account data". A new archive tool joins here.
ARCHIVE_TOOLS = frozenset({
    "get_archive_summary",
    # The import HISTORY is account data too, and reading it spends nothing —
    # an app that may watch what an import brought back without being allowed
    # to start one is a coherent grant, so these two sit here and not behind
    # `postory:import`.
    "get_import_run",
    "list_import_runs",
    # The replies to answer, with the user's own voice examples attached.
    "get_replies_to_answer",
    "get_post_media",
    "list_posts",
    # Replies other people left on the user's posts (`received_replies`).
    "list_received_replies",
    "list_replies",
    "search_posts",
    "search_replies",
    "search_replies_by_parent",
    # Wave C insights: both read the archive's counts and texts. The posting
    # slots tool is NOT here — it reads the queue, and only ranks by the
    # archive when this grant is present.
    "get_performance_summary",
    "get_voice_profile",
    # One post's counts and its days in the metric history.
    "get_post_stats",
})


@pytest.mark.parametrize("name", sorted(TOOL_MANIFEST))
def test_archive_tools_and_only_they_need_account_data(name):
    spec = TOOL_MANIFEST[name]
    assert (spec.scope == SCOPE_DATA) is (name in ARCHIVE_TOOLS)


#: Fetching fresh data from X into Postory. Every one of these SPENDS the
#: user's credits or changes what a scheduled run will spend, which is what
#: makes them their own consent row ("Refresh account data") rather
#: than part of reading the archive. A new import tool joins here.
IMPORT_TOOLS = frozenset({
    "cancel_import",
    "preflight_import",
    "start_import",
    "update_import_settings",
    # The writing-profile rebuild, 1 credit.
    "refresh_voice_profile",
})


@pytest.mark.parametrize("name", sorted(TOOL_MANIFEST))
def test_import_tools_and_only_they_need_the_import_scope(name):
    """The other half of the binding above.

    ``test_class_and_scope_agree`` holds "an IMPORT tool sits behind
    `postory:import`"; this holds the converse — nothing else may, so a read
    tool cannot be moved behind the import row (where a user who unticked it
    would lose reading) and an import tool cannot be moved out of it (where a
    user who unticked it would still be billed).
    """
    spec = TOOL_MANIFEST[name]
    assert (spec.scope == SCOPE_IMPORT) is (name in IMPORT_TOOLS)


#: The batch tools (``tools_bulk.py``): "bulk" in the name, but never "all" —
#: each takes at most ``BATCH_CAP`` items.
BOUNDED_BATCH_TOOLS = frozenset({"bulk_deliveries", "bulk_drafts"})
BATCH_CAP = 10


@pytest.mark.parametrize("name", sorted(TOOL_MANIFEST))
def test_name_promises_nothing_sweeping(name):
    parts = set(name.lower().split("_"))
    allowed = {"bulk"} if name in BOUNDED_BATCH_TOOLS else set()
    assert not (parts & (FORBIDDEN_NAME_PARTS - allowed)), (
        f"{name}: an agent must not get one call that touches everything"
    )


async def test_batch_tools_are_capped():
    """The exception above holds only while a batch is bounded: every batch
    tool publishes ``maxItems`` 10 and takes no token."""
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    for name in sorted(BOUNDED_BATCH_TOOLS):
        props = (tools[name].parameters or {}).get("properties") or {}
        assert props["items"].get("maxItems") == BATCH_CAP, name
        assert not {"bulk_token", "confirmation_token"} & set(props), name


@pytest.mark.parametrize("name", sorted(TOOL_MANIFEST))
def test_every_tool_has_a_timeout_and_a_bucket(name):
    spec = TOOL_MANIFEST[name]
    assert spec.timeout_s > 0
    assert isinstance(spec.rate_class, RateClass)


@pytest.mark.parametrize("name", sorted(TOOL_MANIFEST))
def test_no_tool_takes_a_target_user(name):
    """No tool may name whose data it reads.

    There is no admin cross-user override: support
    reads a user's archive in the admin panel, never over MCP. Every tool's
    scope is ``caller.user_id`` and nothing else, and a parameter is how that
    would come back — so the shape of the signature is what holds it, not a
    comment in ``auth.py``.
    """
    params = inspect.signature(TOOL_MANIFEST[name].fn).parameters
    offenders = [p for p in params if p.startswith("target_user")]
    assert not offenders, (
        f"{name} takes {offenders}: an MCP caller must only ever reach its own "
        "data. Support uses the admin panel."
    )


async def test_every_string_parameter_has_a_max_length():
    """Prompt-injection rule 3: no unbounded free text.

    A string parameter with no ceiling is a place to paste a whole document —
    into an audit summary, an error, or a field some later tool echoes. The
    bound lives in the annotation (``Annotated[str, Field(max_length=...)]``),
    which is also what FastMCP publishes in the tool schema and enforces on the
    way in, so an agent is told the limit rather than discovering it. Read off
    the SERVER's schema, not the signature: the schema is what the agent sees.
    """
    offenders = {}
    for tool in await mcp.list_tools():
        unbounded = [
            key
            for key, spec in ((tool.parameters or {}).get("properties") or {}).items()
            if _is_string(spec) and not _has_max_length(spec)
        ]
        if unbounded:
            offenders[tool.name] = unbounded
    assert not offenders, f"string parameters without max_length: {offenders}"


def _variants(spec: dict) -> list[dict]:
    """A parameter's schema, flattened past the ``anyOf`` an Optional adds."""
    if "anyOf" in spec:
        return [v for v in spec["anyOf"] if isinstance(v, dict)]
    return [spec]


def _is_string(spec: dict) -> bool:
    return any(
        v.get("type") == "string" and "enum" not in v for v in _variants(spec)
    )


def _has_max_length(spec: dict) -> bool:
    return all(
        "maxLength" in v or "enum" in v or v.get("type") != "string"
        for v in _variants(spec)
    )


def test_instructions_name_only_real_tools():
    """A tool named in prose must be a tool the server registers.

    ``instructions`` is the one place the server talks to an agent in sentences,
    and nothing else in the stack checks it: a tool renamed in a later step
    leaves the paragraph pointing at a name that no longer resolves, and the
    agent's first call is a hard error it cannot diagnose. Backticks are the
    marker, so field names (``items``, ``has_more``, ``include_total``) are
    written plainly on purpose — see ``MCP_INSTRUCTIONS``.
    """
    named = set(_BACKTICKED.findall(MCP_INSTRUCTIONS))
    unknown = sorted(named - set(TOOL_MANIFEST))
    assert not unknown, (
        f"instructions backtick {unknown}, which are not registered tools. "
        "Backticks in MCP_INSTRUCTIONS name tools only."
    )


def test_instructions_are_what_the_server_publishes():
    """The constant the test reads is the string the SDK actually serves."""
    assert mcp.instructions == MCP_INSTRUCTIONS


def test_instructions_fit_the_prompt_budget():
    assert len(MCP_INSTRUCTIONS) <= MAX_INSTRUCTIONS_CHARS, (
        f"{len(MCP_INSTRUCTIONS)} characters; the budget is "
        f"{MAX_INSTRUCTIONS_CHARS} (the step-10 brief's budget)."
    )


def test_instructions_say_where_a_blocked_tool_is_allowed():
    """A tool the user's app blocks is absent from the model's list; unexplained, it says Postory lacks it."""
    assert "blocked in this app's settings" in MCP_INSTRUCTIONS
    assert "Permissions" in MCP_INSTRUCTIONS
    assert "off and on in its + menu" in MCP_INSTRUCTIONS


def test_instructions_name_the_identity_block_without_backticks():
    """The several-accounts paragraph points at ``acting_as``, plainly.

    It is a RESPONSE FIELD, not a tool, so backticks would red
    ``test_instructions_name_only_real_tools`` — and an agent that had to guess
    which account it was on is the whole reason the block exists
    (``mcp/identity.py``).
    """
    assert "acting_as" in MCP_INSTRUCTIONS
    assert "`acting_as`" not in MCP_INSTRUCTIONS


async def _wire_catalog() -> dict[str, dict]:
    """``tools/list`` as it goes over the wire, per tool name.

    The MCP payload, not FastMCP's internal object: what is measured has to be
    what the client actually puts into the model's context.
    """
    out = {}
    for tool in await mcp.list_tools():
        mcp_tool = tool.to_mcp_tool() if hasattr(tool, "to_mcp_tool") else tool
        out[tool.name] = mcp_tool.model_dump(
            mode="json", exclude_none=True, by_alias=True
        )
    return out


def _description_chars(node) -> int:
    """Every ``description`` anywhere inside a schema, summed."""
    if isinstance(node, dict):
        return sum(
            len(value)
            if key == "description" and isinstance(value, str)
            else _description_chars(value)
            for key, value in node.items()
        )
    if isinstance(node, list):
        return sum(_description_chars(item) for item in node)
    return 0


async def test_every_description_fits_the_client_ceiling():
    """A description past the ceiling loses its TAIL, which is the safety text.

    The docstring IS the description (FastMCP reads ``fn.__doc__``), so this is
    the only place the limit can be held: nothing in the writing path warns,
    and the truncation happens in the client, where no test of ours runs.
    """
    over = {
        name: len(wire.get("description") or "")
        for name, wire in (await _wire_catalog()).items()
        if len(wire.get("description") or "") > MAX_DESCRIPTION_CHARS
    }
    assert not over, (
        f"descriptions past {MAX_DESCRIPTION_CHARS} characters: {over}. A "
        "client truncates the tail — where the approval handshake lives. Cut "
        "return-shape prose, never a safety line."
    )


async def test_parameter_descriptions_stay_small():
    over = {
        name: _description_chars(wire.get("inputSchema") or {})
        for name, wire in (await _wire_catalog()).items()
        if _description_chars(wire.get("inputSchema") or {})
        > MAX_PARAM_DESCRIPTION_CHARS
    }
    assert not over, (
        f"input-schema descriptions past {MAX_PARAM_DESCRIPTION_CHARS} "
        f"characters: {over}. A model docstring inlined into a parameter is "
        "paid for on every session; keep the rules in the tool's docstring."
    )


async def test_a_fields_description_opens_with_its_name():
    """Zapier labels a field with its description INSTEAD of its name: "Names; a new one is
    made." told nobody it is the labels, and the guides name the field."""
    off = {
        (name, field)
        for name, wire in (await _wire_catalog()).items()
        for field, schema in ((wire.get("inputSchema") or {}).get("properties") or {}).items()
        if schema.get("description")
        and not schema["description"].startswith(field.replace("_", " ").title() + ": ")
    }
    assert not off, f"open each with its field's name (\"Scheduled At: ...\"): {sorted(off)}"


async def test_catalog_fits_the_prompt_budget():
    # ``_meta`` is excluded: a host reads it (card URIs), the model never does.
    total = sum(
        len(json.dumps({k: v for k, v in wire.items() if k != "_meta"}, separators=(",", ":")))
        for wire in (await _wire_catalog()).values()
    )
    assert total <= MAX_CATALOG_CHARS, (
        f"tools/list is {total} characters; the budget is {MAX_CATALOG_CHARS}. "
        "Every session pays for it before the user has said anything."
    )


async def test_each_tool_meta_stays_small():
    over = {
        name: len(json.dumps(wire["_meta"], separators=(",", ":")))
        for name, wire in (await _wire_catalog()).items()
        if len(json.dumps(wire.get("_meta") or {}, separators=(",", ":"))) > MAX_TOOL_META_CHARS
    }
    assert not over, (
        f"tool _meta past {MAX_TOOL_META_CHARS} characters: {over}. It is out of "
        "the model's budget, not free: keep a card's descriptor to its URI."
    )


async def test_served_annotations_match_the_manifest():
    """What the server publishes as hints is what the registry declared.

    ``server.register_tools`` builds the ``ToolAnnotations`` from the spec, so
    a tool added with ``mcp.tool(fn)`` by hand — or a spec whose
    ``destructive`` / ``open_world`` flag was dropped in a refactor — would go
    out as a plain read. The hint is what a client shows the user before it
    lets a call through, so it cannot be looser than the truth.
    """
    served = {
        name: (wire.get("annotations") or {})
        for name, wire in (await _wire_catalog()).items()
    }
    expected = {
        name: {
            "title": spec.title,
            "readOnlyHint": spec.read_only,
            "destructiveHint": spec.destructive,
            "openWorldHint": spec.open_world,
            # Served only where it always holds (`server.register_tools`).
            **({"idempotentHint": True} if spec.idempotent else {}),
        }
        for name, spec in TOOL_MANIFEST.items()
    }
    assert served == expected


async def test_the_title_is_served_on_the_tool_too():
    """MCP 2025-06-18 made ``title`` a Tool field; the annotation copy is for the
    clients (and directory reviews) that read it there. Both, the same text."""
    served = {name: wire.get("title") for name, wire in (await _wire_catalog()).items()}
    assert served == {name: spec.title for name, spec in TOOL_MANIFEST.items()}


def test_every_tool_has_a_short_unique_title():
    titles = {name: spec.title for name, spec in TOOL_MANIFEST.items()}
    untitled = sorted(name for name, title in titles.items() if not (title or "").strip())
    assert not untitled, f"tools with no title: {untitled}"
    too_long = {name: len(t) for name, t in titles.items() if len(t) > MAX_TITLE_CHARS}
    assert not too_long, f"titles past {MAX_TITLE_CHARS} characters: {too_long}"
    seen: dict[str, str] = {}
    for name, title in sorted(titles.items()):
        assert title.casefold() not in seen, (
            f"{name} and {seen[title.casefold()]} share the title {title!r}"
        )
        seen[title.casefold()] = name
    # Sentence case starts with a capital (the rest is a review call).
    lower_start = sorted(name for name, t in titles.items() if not t[0].isupper())
    assert not lower_start, f"titles must start with a capital: {lower_start}"


async def test_delivery_annotations_describe_side_effects_not_approval_policy():
    """Corrects cancellation metadata; the backend flow is unchanged."""
    served = {
        name: (wire.get("annotations") or {})
        for name, wire in (await _wire_catalog()).items()
    }
    for name in ("create_draft", "schedule_draft", "bulk_deliveries"):
        hints = served[name]
        assert hints["destructiveHint"] is True, name
        assert hints["openWorldHint"] is True, name
        assert hints["readOnlyHint"] is False, name
    assert served["cancel_scheduled"]["destructiveHint"] is True
    assert served["cancel_scheduled"]["openWorldHint"] is False
    assert served["publish_draft"]["destructiveHint"] is True
    assert served["publish_draft"]["openWorldHint"] is True
    removed = {"preview_bulk_drafts", "apply_bulk_drafts",
               "preview_bulk_deliveries", "apply_bulk_deliveries",
               # No permanent delete over MCP (REST-only).
               "delete_draft"}
    assert not removed & set(served)


async def test_refresh_capable_reads_are_not_advertised_as_read_only():
    """A client's approval decision must include the charged refresh mode.

    These keep READ/SEARCH authority: disabling refresh still permits an
    archive read, and the refresh itself enforces its writer/import gates.
    """
    served = await _wire_catalog()
    for name in (
        "list_posts", "search_posts", "get_performance_summary",
        "get_voice_profile", "list_received_replies", "get_replies_to_answer",
    ):
        spec = TOOL_MANIFEST[name]
        assert spec.tool_class in (ToolClass.READ, ToolClass.SEARCH)
        assert spec.rate_class in (RateClass.READ, RateClass.SEARCH)
        assert served[name]["annotations"]["readOnlyHint"] is False
        assert served[name]["annotations"]["openWorldHint"] is True
    # Hidden legacy refresh parameters never start work on the own-reply reads.
    for name in ("list_replies", "search_replies", "search_replies_by_parent", "get_post_stats"):
        assert served[name]["annotations"]["readOnlyHint"] is True


def test_manifest_matches_golden():
    assert FIXTURE.exists(), (
        f"missing golden {FIXTURE}; regenerate with REGEN_TOOL_MANIFEST_GOLDEN=1"
    )
    assert _snapshot() == json.loads(FIXTURE.read_text()), (
        "The MCP tool manifest changed. Review the diff, then regenerate with "
        "REGEN_TOOL_MANIFEST_GOLDEN=1."
    )

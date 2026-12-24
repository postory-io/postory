"""Agent v2's instruction budget: what every chat_agent call sends before the
chat — its static instruction and each tool's declaration — rendered and held under a ceiling.

Ceilings are the sizes measured when set, +10% (characters):

    static instruction 15,688 -> 17,250
    web_search 453 · get_my_posts 2,922 · get_my_performance 1,263 · get_received_replies 661
    refresh_channel 689 · get_replies_to_answer 1,559 · propose_replies 1,066 · get_calendar 684
    get_free_slots 519 · get_post_stats 528
    find_calendar_posts 1,440 · look_at_photo 617 · get_post_setup 600 · get_postory_help 311
    all tools 15,445 -> 17,000

S3: apply_actions 8,441 -> 9,290 (the batch's full schema, every kind); the static
instruction 16,846 with its rules (ceiling kept); all tools 23,907 -> 26,300.

S4-S5: apply_actions 12,530 -> 13,780 (edit, thread, schedule, publish, manage and image
fields); the static instruction 17,765 -> 19,400 (refs, $N, schedule, settings and undo rules); all
tools 27,996 -> 30,800.

D1 fix: the board is listed whole up to 6,000 characters of post text (prompt.BOARD_FULL_CHARS);
six 1,000-character posts render 6,872 -> 7,560; a larger board with its selected post whole 3,832 -> 4,220.

E1 audit: v1's chat capabilities v2 lacked (media on a post, settings and skills, fix / retry /
duplicate / shared text, a picture in the chat, the image model): apply_actions 15,668 -> 17,240;
get_post_setup 723 -> 800 (media, library); get_my_settings 264 -> 290; the static instruction 18,783 (ceiling
kept); all tools 31,603 -> 34,800.

get_post_setup returns a board post's whole text (a long board lists it cut) 859 -> 945;
find_calendar_posts asks for the posts' language, both when unsure, 1,602 -> 1,760; all tools 32,816 (ceiling kept).

A YouTube cover is a setting, never post media (the static instruction's media rule, the
Setting's photo field, get_post_setup's cover): the static instruction 19,481 -> 21,400; apply_actions 17,180
and get_post_setup 917 (ceilings kept).

The 18 CHAT_GAP operations: refresh_channel out (a refresh is the data
action, priced first); get_connect_link 594 -> 655, search_mentions 542 -> 600, get_my_replies 1,001 -> 1,100,
get_account_data 874 -> 960 in; look_at_photo (a saved post's image) 1,059 -> 1,165; get_my_settings (presets,
voice profile) 784 -> 865; apply_actions (media, data, set_default_account) 18,920 -> 20,810; the static
instruction 20,016 (ceiling kept); all tools 38,413 -> 42,250.

The 4 CHAT_GAP operations: get_my_settings parts account and posting_times
865 -> 1,060 (963); apply_actions (posting_times, repeat, auto_plug kinds; an account's page sections) 20,810 ->
25,040 (22,761); the static instruction 21,333 (ceiling kept); all tools 42,250 -> 47,100 (42,818).

A new board by the choice action: the static instruction's choice rule
21,333 -> 23,650 (21,504); apply_actions 23,448, get_post_setup (can_make) 941, all tools 43,529 (ceilings kept).

The media library: get_my_settings part media 1,060 -> 1,365 (1,240);
apply_actions (the library kind) 25,040 -> 28,500 (25,913); the static instruction 22,046, all tools 44,183
(ceilings kept).

get_my_settings part media finds a file past the first page (search, page)
1,365 -> 1,630 (1,479).

(the chat token cut): every rule once, in its best home — routing in the static
instruction, what a field or tool does in its own description — and pydantic's titles out of the declarations.
Measured +5%: the static instruction 22,046 -> 12,234 (12,850; Gemini countTokens 5,956 -> 3,221); all tools
44,183 -> 36,439 (38,260; 11,294 -> 9,224 tokens), apply_actions 25,913 -> 23,239 (24,400), each tool below; the
board, its posts' accounts on their own lines now, at the cap 6,435 (6,760), a larger one 3,287 (3,460).

A sent post's text on its network and a post's preview and client review links:
apply_actions (the share and published kinds) 24,400 -> 26,490 (25,226); the static instruction's routing
line 12,719 (ceiling kept); all tools 38,260 -> 40,350 (38,426).

(re-applied over): RSS feeds and the writing-profile rebuild:
get_my_settings part feeds 1,140 -> 1,270 (1,206); apply_actions (the feed kind, data rebuild_profile) 26,335, the
static instruction 12,729, all tools 39,660 (ceilings kept).

Presets, post labels and notification switches, and an ask to disconnect an account
answered with the Channels link: apply_actions (the preset, label and notifications kinds,
manage disconnect) 26,490 -> 28,600 (28,461; a label's colour named by its word, the schemas trimmed from 29,274);
get_my_settings parts labels and notifications 1,269 (ceiling kept); the static instruction's settings line
12,821 (ceiling kept); all tools 40,350 -> 42,000 (41,849).

A preset's image settings and an explicit empty account list:
apply_actions 28,600 -> 28,800 (28,668; the image options ride get_my_settings' answer, not the schema); all tools
42,000 -> 42,250 (42,056).

What a Elements photo is for: the static instruction 12,821 -> 13,083 (the rule's 3 lines).

Chat: the elements by chat: apply_actions (save_element, delete_element)
28,800 -> 29,400 (29,195); get_my_settings part elements 1,270 -> 1,480 (1,449); the static instruction (an item meant without $,
its images brought here) 13,150 -> 13,300 (13,221); all tools 42,250 -> 42,950 (42,763).
A create's single_post and its quote ("one post" over the Thread format): apply_actions
28,800 -> 28,850 (28,829); all tools 42,217 (ceiling kept). The chat's post format is a per-turn line, not the core.

use_skill 346 -> 365 (one of the user's auto-apply skills taken for the turn; the catalog and
its rule are per-turn, absent with no skill to take); all tools 42,250 -> 42,650 (42,584).

Both together (the merge of): apply_actions 29,500 (29,471); all tools 43,450 (43,406).

Trimmed: get_replies_to_answer 991 (it had grown to 1,031); all tools 43,448 (ceilings kept).

On for everyone: the ideas' description (+68 over the angles' one): apply_actions
29,500 -> 29,570 (29,539); all tools 43,450 -> 43,520 (43,516).

A create's closed_facts, its line as short as it stays clear (+100): apply_actions 29,570 ->
29,640 (29,639); all tools 43,520 -> 43,660 (43,648 with).

A Setting's shortened flag and its rule's one line (+105, +76): apply_actions 30,000 -> 30,110
(30,101); all tools 43,900 -> 44,000 (43,988); the static instruction 13,300 -> 13,315 (13,314).

A create's slide_media and a thread's networks with its quote (+357, trimmed): apply_actions
29,640 -> 30,000 (29,996); all tools 43,660 -> 43,900 (43,883).

A create's layout, its line as short as it stays clear (+106): apply_actions 30,110 -> 30,210
(30,207); all tools 44,000 -> 44,100 (44,094).

single_post's line names "as one single post" and "no thread anywhere" (+35): apply_actions
30,210 -> 30,250; all tools 44,100 -> 44,140.

save_skill's skill_cover, a skill's own picture (+115): apply_actions 30,250 -> 30,380
(30,365); all tools 44,140 -> 44,250 (44,223).

An image's chat_only and its target said true (+148): apply_actions 30,380 -> 30,520 (30,513);
all tools 44,250 -> 44,380 (44,371).

fix_issues' split_quote, one account's over-limit version split (+249): apply_actions 30,520 ->
30,770 (30,762); all tools 44,380 -> 44,630 (44,620).

from_source on create, edit and thread, a few words each (+298): apply_actions 30,770 ->
31,070 (31,060); all tools 44,630 -> 44,930 (44,918).

The board's legend for an account's own version (+136): the board at the cap 6,571, a larger one
3,423 (ceilings kept); a marked account adds 20 ("(own text, 2 parts)") to some 30. fix_issues names the account or
network the user named (+50): apply_actions 31,070 -> 31,120 (31,110); all tools 44,930 -> 44,980 (44,968).

"fix them" with no fault of the wording named is fix_issues, never a format (+191; ThreadAction's
own "a single post becomes a thread" cut, -49): the static instruction 13,315 -> 13,460 (13,457).

An image's targets, redo_of, fresh and add, the media kind's use_version (+757): apply_actions
31,120 -> 31,870 (31,867); all tools 44,980 -> 45,730 (45,725).

The model, post type, resolution and shape a message names, each with its quote — fields bare, what
they take is in the turn's own list (+503): apply_actions 31,870 -> 32,380 (32,370); all tools 45,730 -> 46,240 (46,228).

use_skill also applies a chat preset the message names (one more argument, the docstring cut to
fit, +84): use_skill 365 -> 435 (431); all tools 46,240 -> 46,330 (46,312). When one applies is per-turn.

The zone a time was said in and its quote, on a create's place and a schedule (+358; an API or
automation caller writes UTC, and code asked the hour again): apply_actions 32,380 -> 32,740 (32,728); all tools
46,330 -> 46,680 (46,670).

An edit's targets_quote, the user's words naming a post outside the ones they ticked (+89):
apply_actions 32,740 -> 32,830 (32,817); all tools 46,680 -> 46,770 (46,760).

A photo sent goes on a new post only when asked or the post is about it; one sent to read from
(a screenshot of facts) is a create's material_photos, kept off it (a generation put the screenshot on its draft):
the static instruction 13,460 -> 13,660 (13,655); apply_actions 32,830 -> 32,950 (32,938); all tools 46,770 -> 46,890
(46,881).

A place's and a schedule's hour_quote, the user's words naming the hour, and the parts of the day's
hours (+227, +62): the static instruction 13,660 -> 13,890 (13,882); apply_actions 32,950 -> 33,010 (33,000); all
tools 46,890 -> 46,960.

An image's targets_quote, the words naming the ticked posts it goes on (+115): apply_actions
33,010 -> 33,140 (33,125); all tools 46,960 -> 47,080 (47,068).

v2: how their own account does is answered from its posts and numbers, one another product line last
(the 11-28 rule lived only in the consultant, which v2 turns never reach); two duplicate lines cut (-110): the
static instruction 13,890 -> 14,220 (14,215).

Postory reviews no posts or accounts — the review rule left for a short decline that
points to Analytics and another product: the static instruction 14,220 -> 14,100 (14,094).

A bug report, feature request or feedback to the Postory team (the support kind, its
routing line, +429, +83): apply_actions 33,140 -> 33,570 (33,569); the static instruction 14,100 -> 14,190 (14,183);
all tools 47,080 -> 47,520 (47,512). Same day, its `support` op (Contact support: a question, payment or account
problem; the routing line says a question it can answer is answered): apply_actions 33,570 -> 33,620 (33,614); the
static instruction 14,190 -> 14,250 (14,245);
all tools 47,520 -> 47,560 (47,557).

The chat's connected tools — use_connector turns one on for the chat (new, 393), and
get_my_settings reads them (part "connectors", +3): get_my_settings 1,480 -> 1,485 (1,483); all tools 47,560 -> 47,990
(47,984). The connectors' own tools are per turn (a toolset), outside this list.

hour_quote's example names a distance from now ("in 3 hours", +14; on the 2nd after 21:00
the at_quote's "3" is taken for the date's day number and the time was asked again): the static instruction 14,250 ->
14,260 (14,259).
An AI video offered on a priced card, never made in the turn (the video kind: its 12
template ids and 5 model names, +950; its routing line, +83): apply_actions 33,620 -> 34,600 (34,564); the static
instruction 14,250 -> 14,340 (14,328); all tools 47,560 -> 48,540.

The asked-for video made at once with the Video pill's settings — its
model_quote, aspect_quote and seconds_quote (the words beat the pill) and end_photo; its routing line made shorter
(+195): apply_actions 34,600 -> 34,800 (34,759); the static instruction 14,331 (ceiling kept); all tools
48,540 -> 48,740 (48,702).

A template only one they ask for by name, those needing a photo marked, with its
template_quote (one the agent picked itself never refuses); the video's message never claims a start (+148):
apply_actions 34,800 -> 34,950 (34,907); the static instruction 14,331 (ceiling kept); all tools 48,740 -> 48,900.

A video starts or ends on a picture an image action before it in the call draws
(start_image, end_image; the routing line says so, +168, +75): apply_actions 35,050 -> 35,200 (35,180); the static
instruction 14,340 -> 14,410 (14,406); all tools 49,000 -> 49,150.
A video's reference_photos — chat photos of what is in the scene (a logo),
never frames — and the routing line saying so, start_image only when they ask for that picture too (+105, +51):
apply_actions 35,200 -> 35,320 (35,305); the static instruction 14,410 -> 14,470 (14,461); all tools
49,150 -> 49,260 (49,248).
("…"): seedance-2.0-fast joins the video model
names (+19): apply_actions 35,320 -> 35,345 (35,324); all tools 49,690 -> 49,710 (49,695).
A video's audio — library audio ids it moves to, Seedance (+101; no routing
line: the Video pill carries it): apply_actions 35,500 -> 35,620 (35,601); all tools 49,880 -> 49,980 (49,972).
(integrated/2): a video's check_first (they ask to see it first: offered, not
made) and the resolution and sound its words name, each with its quote; the video's docstring cut (+191); the
routing line says check_first, shortened elsewhere (+6): apply_actions 35,620 -> 35,800 (35,792); the static
instruction 14,474 (ceiling kept); all tools 49,980 -> 50,170 (50,163).

("…"): a video's files take their roles from the words
naming them (Photo N / Video N / Audio N), reference_videos from chat numbers, audio from Audio N; the routing
line says each role (+753, trimmed from +950): apply_actions 35,800 -> 36,300 (36,201); the static instruction
14,480 -> 15,300 (15,227); all tools 50,170 -> 50,650 (50,572).

(one text on every network unless asked; no account asked before writing): create's
per_network field and the account rule: apply_actions 36,300 -> 36,400 (36,363); the static instruction
15,300 -> 15,350 (15,310); all tools 50,650 -> 50,750.

(join chat videos without re-encoding): the join_videos routing line (+170) and the
video action's join_videos field: the static instruction 15,550 -> 15,800 (15,750). The same day the join became
an edit (join, trim, cut, replace a part: edit_parts, its four examples in the routing line): 15,800 -> 15,850 (15,840).
Chat presets removed — the preset kind out of apply_actions, the presets
part out of get_my_settings, the preset argument out of use_skill, the presets line out of the static instruction:
every size only shrinks; ceilings kept until the next measure.
Rebased over MEDIA's video edit: Elements' @ lines and the element-reference video
routing met the edit_parts lines: the static instruction 15,850 -> 16,000 (15,986).
("…"): a video starts on or shows the still
a frame_at action of the same call took (start_image widened, reference_images; the frame line says so, +85): the
static instruction 16,000 -> 16,100 (16,071).
Cancel or resume the library space or paid channels renewal (the renewal kind, +335; part renewals,
+20; "renewals" in the settings line, +7): apply_actions 36,400 -> 36,550 (36,534); get_my_settings 1,485 -> 1,510
(1,505); all tools 50,750 -> 50,900 (50,874); the static instruction 16,098 (ceiling kept).
(skills work like Claude Code): use_skill loads a skill whose "when to use" fits, and a
part of a long default by its key (the part argument, the docstring reworded), and a manage action turns a skill
on or off or always (skill_on, skill_always, +228): use_skill 435 -> 542 (493); apply_actions 36,550 -> 36,800
(36,778); all tools 50,900 -> 51,400 (51,251); the static instruction 16,098 (ceiling kept).
(a skill may run only when called): skill_auto, "Use automatically" (+136):
apply_actions 36,800 -> 36,950 (36,914); all tools 51,400 -> 51,550 (51,387).
(the Video Director skill): the video action's prompt_as_is (the agent's finished prompt sent
whole, +~240) and, a sound track laid over an edit (audio beside edit_parts, audio_mode, audio_at,
audio_from, +~400; the edit line "music or a voice-over on it: audio", +40): apply_actions 37,000 -> 37,560 (37,555);
all tools 51,550 -> 52,050 (52,044); the static instruction 16,100 -> 16,140 (16,134).
Change inside a video: the video action's change (from_video changed in place, motion and sound kept;
+205) and its routing line (+197): apply_actions 37,670 -> 37,880 (37,875); all tools 52,840 -> 53,050 (53,044); the
static instruction 16,140 -> 16,340 (16,337).
The cover line and's chat-video line left the static instruction 16,420 > 16,340 and
The slide_media wording apply_actions 37,973 > 37,890 red at HEAD (a chat document is the user's own text
too, +22): the static instruction 16,340 -> 16,450 (16,444); apply_actions 37,890 -> 37,980 (37,973); all tools
53,060 -> 53,150 (53,142).
(a script with headings and icons no one could copy, and "take the last frame" of a
clip with a person refused by Seedance): text to copy goes in a plain ```text block, a video's spoken words in
English (+180): the static instruction 16,450 -> 16,650 (16,626); an image made from the still a frame_at action of
the call took (from_images, +118): apply_actions 37,980 -> 38,110 (38,098); all tools 53,150 -> 53,280 (53,267).
A voice Element — save_element's category voice and its sample (library_file, +108):
apply_actions 38,110 -> 38,220 (38,206); all tools 53,280 -> 53,390 (53,375).
(a new chat's first call had reached 22k tokens): a rare kind's fields, and manage's settings
ops', come once the chat needs them (``rare_kinds``): apply_actions 37,673 -> 26,037 (26,500); all tools 52,842 ->
41,206 (41,750). A new kind few chats use goes there, one line in ``RARE``; every kind whole stays under 37,700.
Sets in the chat — the rare kind set, a create's set, get_my_settings part
sets: every kind whole 37,677 -> 38,280 (ceiling 37,700 -> 38,300; the set kind loads only in a chat that reads its
Sets); get_my_settings 1,510 -> 1,520 (1,516).
A prompt or tool that grows past its ceiling is a choice: trim it, or raise the number here
with the new measure.
"""

from __future__ import annotations

import pytest
from google.adk.tools import FunctionTool

from app.agents.graph.agent_v2.apply_tool import ApplyActionsTool
from app.agents.graph.agent_v2.prompt import CHAT_AGENT_STATIC_INSTRUCTION
from app.agents.graph.agent_v2.workflow import CHAT_AGENT_TOOLS

pytestmark = pytest.mark.unit

STATIC_CEILING = 18_700  # 12-23 AGENT: "publish it" publishes at once, never unasked (18,686); 12-23 AGENT: a text, thought or idea sent with no request is written at once, one post or three; 12-22 AGENT: a text over one network is offered parts or a shorter text, then goes out there (+230); 12-22 MEDIA: a picture put on a background is backdrop, never image (17,948); 12-13 the whole chat is read, no quotes; 12-13 a character from a person's photo, on any model (17,599); 12-12 MEDIA: one hero is one picture, its outfits drawn apart (17,480); 12-12: the chat itself as a public link (17,087); 12-11: a next part as the video-director skill says (16,999; 16,971 at HEAD); 12-09: next part of Video N → continue_video (16,721)
TOOLS_CEILING = 43_150  # 12-22 MEDIA: the backdrop kind listed; 12-16 MEDIA: the audio kind listed, a video track's end, repeat and fade; 12-16 MEDIA: watch_video, an uploaded video read (42,015); 12-14: the rare kinds' fields on demand (41,206; 52,842 before it); 12-13 no action proves its words: every quote field gone (52,842; 54,770 before it); 12-13 several library files in one edit; 12-12 a character's props (54,625); 12-12 (54,585); 12-11 a changer looks-only and a character's own voice and places (54,467); 12-11 a picture Element's text from the picture (53,969): start_now, part/of/series, next_step (53,909); 12-09: continue_video (53,530); a voice Element (53,375); from_images (53,267); 12-08 at HEAD: (53,142): read_document and the create's documents (+790); a video's change (+204); 9:16 (53,058)
TOOL_CEILINGS = {
    "web_search": 270, "get_my_posts": 1_210, "get_my_performance": 960, "get_received_replies": 440,
    "get_replies_to_answer": 1_000, "propose_replies": 910, "get_calendar": 590,
    "get_free_slots": 410, "get_post_stats": 410,
    "find_calendar_posts": 1_440, "look_at_photo": 1_110, "read_link": 430, "get_post_setup": 625,
    "get_my_settings": 1_520, "get_postory_help": 175, "get_connect_link": 550, "search_mentions": 535,
    "get_my_replies": 935, "get_account_data": 800, "use_skill": 542, "use_connector": 395, "apply_actions": 27_300,  # 12-22 MEDIA-12: a video's resolution_words, the picked resolution stays (27,272); 12-22 MEDIA: the backdrop kind's line (27,235); 12-20 a model named stays the user's: model_once, set_default_model (27,031); 12-16 MEDIA: the audio kind's line and a video track's end, repeat and fade (26,767); 12-14: twelve rare kinds and manage's settings ops on demand (26,037; 37,673 before it, WHOLE_BATCH_CEILING); 12-13 its quote fields gone (37,673); 12-13 several library files in one edit (39,594; 39,466 before it); 12-12 a character's props (39,456); 12-12: share takes the chat's own link (39,416); 12-11 a changer keeps looks-only: motion, gestures, speech (39,298); a character's own voice and places (39,261); 12-11 a picture Element's text from the picture, not its prompt (38,800); start_now, part/of/series, next_step (38,740); 12-09 continue_video (38,361); a voice Element (38,206); from_images (38,098)
    "watch_video": 660,  # 12-16: a chat video read for what it says and shows
    "read_document": 770,  # A chat document read by number
}

#: apply_actions with every rare kind loaded.
WHOLE_BATCH_CEILING = 43_850  # 12-22 a video's resolution_words (43,829); 12-22 the backdrop kind (43,791); 12-20 a model named stays the user's (41,718); 12-16 a Set made or changed from its own fields (40,886)


def _declarations() -> dict[str, str]:
    """Each tool's declaration as the model gets it (JSON)."""
    out = {}
    for tool in CHAT_AGENT_TOOLS:
        tool = tool if hasattr(tool, "_get_declaration") else FunctionTool(tool)
        out[tool.name] = tool._get_declaration().model_dump_json(exclude_none=True)
    return out


def test_the_static_instruction_stays_under_its_ceiling():
    size = len(CHAT_AGENT_STATIC_INSTRUCTION)
    print(f"static instruction: {size} chars (ceiling {STATIC_CEILING})")
    assert size <= STATIC_CEILING


def test_every_tool_declaration_stays_under_its_ceiling():
    declarations = _declarations()
    assert set(declarations) == set(TOOL_CEILINGS), "a tool added or removed: measure it and set its ceiling"
    for name, text in declarations.items():
        print(f"{name}: {len(text)} chars (ceiling {TOOL_CEILINGS[name]})")
        assert len(text) <= TOOL_CEILINGS[name], name
    total = sum(len(t) for t in declarations.values())
    print(f"all tools: {total} chars (ceiling {TOOLS_CEILING})")
    assert total <= TOOLS_CEILING


def test_a_chat_that_loaded_every_rare_kind_stays_under_the_old_size():
    from app.agents.graph.agent_v2.rare_kinds import MANAGE, RARE

    tool = ApplyActionsTool(frozenset({*RARE, MANAGE}))
    assert len(tool._get_declaration().model_dump_json(exclude_none=True)) <= WHOLE_BATCH_CEILING


def test_the_full_product_facts_are_behind_the_help_tool_not_in_the_prompt():
    from app.agents.shared.product_facts import POSTORY_PRODUCT_FACTS

    assert POSTORY_PRODUCT_FACTS not in CHAT_AGENT_STATIC_INSTRUCTION
    assert "get_postory_help" in CHAT_AGENT_STATIC_INSTRUCTION


BOARD_CEILING = 6_760
BIG_BOARD_CEILING = 3_460


def test_the_board_is_listed_whole_under_its_cap_and_the_selected_post_whole_past_it():
    """qa D1: "split post 7 into 3 parts without rewriting" needs the post's own words, never a preview."""
    from app.agents.graph.agent_v2.prompt import board_block

    words = "word " * 198 + "LASTWORD"  # 998 characters: six fit the cap
    full = board_block({"posts": [{"id": f"p{i}", "post": words} for i in range(6)]})
    print(f"board at the cap: {len(full)} chars (ceiling {BOARD_CEILING})")
    assert full.count("LASTWORD") == 6 and len(full) <= BOARD_CEILING
    big_posts = [{"id": f"p{i}", "post": "word " * 299 + f"END{i}"} for i in range(6)]
    big = board_block({"posts": big_posts, "selected_post_id": "p2"})
    print(f"a larger board: {len(big)} chars (ceiling {BIG_BOARD_CEILING})")
    assert "END2" in big and "END1" not in big and len(big) <= BIG_BOARD_CEILING
    # Any other post of a long board is read whole through get_post_setup; a board in full says nothing.
    from app.agents.graph.agent_v2.prompt import BOARD_CUT_LINE

    assert BOARD_CUT_LINE in big and "get_post_setup" in BOARD_CUT_LINE and BOARD_CUT_LINE not in full

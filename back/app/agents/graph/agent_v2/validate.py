"""``apply_actions``' cheap checks: the refs, numbers, accounts and photos an action names are
real, and a text it calls the user's is theirs to the letter.

What the user asked for is the agent's own read of the chat and is never checked here: no action proves its words
(the quote gates before it refused "the bright kitchen" answering the agent's own "where?" — the chat
said it found no request for the video). A refusal names the action, the field and a code; the agent fixes it and calls
again, at most twice a turn (``apply_tool``).
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from app.agents.graph.agent_v2 import named_zone
from app.agents.graph.agent_v2.edition_kinds import NOT_OFFERED
from app.agents.graph.agent_v2.actions import (
    MAX_ACTIONS, MAX_POSTS, AccountsAction, AutoPlugAction, ChoiceAction, CreateAction, DataAction, EditAction, FeedAction,
    ImageAction, LabelAction, LibraryAction, ManageAction, MediaAction, NotificationsAction, PostingTimesAction,
    PublishAction, PublishedAction, RepeatAction, ScheduleAction, SetAction, ShareAction, ThreadAction,
)
from app.agents.shared.turn_named import ELEMENT, SKILL, change_of, left_out, named_instead, other_command
from app.services.chat_attachments.registry import kind as registry_kind

logger = logging.getLogger(__name__)

#: The kinds an adapter runs (``executor.ADAPTERS``); the rest are refused as ``unsupported``.
SUPPORTED_KINDS = ("create", "edit", "thread", "schedule", "accounts", "publish", "manage", "image", "media", "data",
                   "posting_times", "repeat", "auto_plug", "choice", "library", "share", "published", "feed",
                   "label", "set", "notifications", "renewal", "support", "video", "audio", "backdrop")
SUPPORTED_KINDS = tuple(kind for kind in SUPPORTED_KINDS if kind not in NOT_OFFERED)
#: An account's page fields ``set_instructions`` sets: an empty text gives one back to Postory.
PAGE_SECTIONS = ("bio", "writing_profile", "posting_language")
_CLOCK = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")
#: The kinds whose ``$N`` names the posts they made.
MAKES_POSTS = ("create",)
#: The kinds that act on one post (``target``), refused on a create of several (:func:`check_many_posts`).
ONE_POST = ("publish", "thread", "media", "repeat", "auto_plug", "share", "published", "set")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
#: An X post's ceiling for a paid account; the account's own limit clamps it later (``resolve_char_limit``).
X_PAID_LIMIT = 25_000

#: Several posts on one subject without one idea each.
IDEAS_CODE = "ideas_needed"
#: A part the agent wrote for the length the user asked is still over it: told once, never the turn's
#: dead end — its last round lets the cap step cut that text (``apply_tool``).
STILL_OVER_CODE = "still_over_cap"
#: More new posts than the user's credits pay for, some of which fit (``post_credits``).
OVER_CREDITS_CODE = "over_credits"

#: One account's version over its limit, asked split: never a refusal nor a change of the post's accounts.
SPLIT_VERSION_HINT = ("An account's text over its network's limit that the user asks split to fit: schedule "
                      "fix_issues of this post, that account or network, split true; the shared text and the other "
                      "accounts stay. ")

HINTS = {
    OVER_CREDITS_CODE: "These posts (asked) cost more than the user has (cost, balance): their credits pay for the first "
                       "`fits`. Call again with those alone, the creates' counts adding up to fits (count, angles or "
                       "post_topics cut to match), the other actions kept. `message` says you write fits of asked "
                       "now because they have `balance` credits, and that the other `rest` cost `rest_cost`, with `buy` "
                       "exactly as written.",
    IDEAS_CODE: "Posts on one subject: give angles exactly count entries, each a different idea - what that post says, "
                "never its form; from a link, ideas the page holds (read_link first). Posts on different subjects: "
                "post_topics, one per post.",
    "words_not_typed": "The chat's own link opens or closes only on words the user typed in this message: copy them "
                       "exactly in quote, or ask.",
    "resolution_picked": "They picked another resolution on the AI Video pill and it stands: leave resolution empty, or "
                         "give resolution_words, theirs, when they ask for this one.",
    "start_now_not_here": "Leave start_now false: an AI app's turn confirms through its own token.",
    "unknown_ref": "Use a board post number shown in this turn's board list, a \"cal:<id>\" ref "
                   "find_calendar_posts gave, or \"$N\" for the posts an earlier create action N makes.",
    "unsupported_ref": "Here only board posts can be named.",
    "bad_ref": "\"$N\" names an earlier create action of this call (N is its number, from 1).",
    "many_posts": "\"$N\" is several posts and this action takes one: send one create of count 1 per post, naming in "
                  "photos the chat photos each carries, and for each its own action with its own \"$N\".",
    "many_posts_full": "\"$N\" is several posts, this action takes one, and one action per post does not fit in this "
                       "call: leave this action out, write the posts, and say in message which posts are written and "
                       "how to ask for this step next, by the posts' numbers.",
    "no_part_delay": "This network does not support waits between parts: {reason}",
    "root_delay": "Part 1 cannot have a delay: set a wait on a follow-up part.",
    "needs_delay": "Set delay_seconds: 0 clears, otherwise 60–7200 seconds after the previous part.",
    "not_a_thread": "This post is one part: add parts to make it a thread (or edit part 1 to split it).",
    "no_such_part": "Use a part number the post has once the ops before this one ran (op: its place).",
    "split_repeats": ("A split repeats a part's text. One thread action, its ops in order: edit part 1 to its "
                      "first piece, then add each next piece; every word once."),
    "parts_order": "Reordering parts and adding one in the middle: two thread actions, the reorder first.",
    "part_not_theirs": "their_words: text must be the user's own words for the part, copied exactly.",
    "fragment_not_found": "fragment must be copied exactly from that part as the board or get_post_setup shows it "
                          "(as the ops before this one left it).",
    "words_changed": ("These parts lose words of the post with rewrite false. One piece of a part changing: put that "
                      "piece in fragment, copied exactly, and only its new words in text. The user asks to reword the "
                      "part: rewrite true. Otherwise copy the part's other words exactly."),
    "over_part_cap": ("A part would be over its network's per-part limit (over: part, length, cap, network). A post "
                      "split into parts: place the same words so that every part is within it and call again. "
                      "Otherwise fitting it changes the user's words, so do not send it again: tell the user and ask "
                      "— shorten it to fit (then the same action with rewrite true), or keep the parts as they are. "
                      "The user already named the length: char_limit, and the part's text written by you within it, "
                      "rewrite true."),
    "over_asked_cap": ("The user asked for at most cap characters and this leaves a part over it (over: part, length, "
                       "cap, aim). Never the same ops again: write each such part's whole text yourself, shortened to "
                       "about aim characters (a merge: the merged part's text in its op; a part you left as it "
                       "is: an edit op for it), with rewrite true, char_limit kept."),
    STILL_OVER_CODE: ("Your text for these parts is over the length the user asked (over: part, length, cap, aim): "
                      "write each again, shortened to about aim characters, the rest of the call the same."),
    "no_threads": ("This post goes to network, which takes no threads; nothing was changed. " + SPLIT_VERSION_HINT +
                   "Otherwise, only when the user names an account or network of theirs that takes them: schedule "
                   "set_accounts of this post to it first in this call, then the thread, each part within that "
                   "network's limit. Otherwise tell the user."),
    "not_for_all": ("This post also goes to networks, which take no threads (part 1 alone goes out there), and the "
                    "thread is for the network the user named; nothing was changed. " + SPLIT_VERSION_HINT +
                    "Otherwise schedule set_accounts of this post, accounts_mode only, to the account(s) the user "
                    "named first in this call, then the same thread."),
    "needs_text": "Write the part's whole text.",
    "needs_time": "Give at (local 'YYYY-MM-DDTHH:MM'), or ask the user for the time.",
    "unknown_zone": "An IANA name ('Europe/London') or an offset ('+02:00').",
    "needs_accounts": "Name the accounts (ids) or networks to add or remove.",
    "title_too_long": "Over that network's title limit. Their title: send it shortened to fit, shortened true.",
    "needs_settings": "Give each setting's key and value.",
    "needs_community_link": "An X community is set from its link (x.com/i/communities/<id>) or id: ask the user "
                            "for it.",
    "needs_language": "Name the language.",
    "restore_needs_cal": "Name the archived post by the cal: ref find_calendar_posts gave (status archived).",
    "needs_target": "Name the post.",
    "unsupported": "This change cannot be made in this chat yet: tell the user, never pretend it was done.",
    "bad_count": "count is 1-10.",
    "over_network_limit": "The network allows fewer characters: use its limit or ask the user.",
    "unknown_network": "Use one of the networks the user can post to.",
    "unknown_account": "Use an account id from the user's connected accounts.",
    "no_such_photo": "Use a photo number the chat has.",
    "too_many_images": "One picture takes at most `limit` images in all: from_photos, example_photos and every "
                       "@element in its prompt together. Keep the ones the user's words need most, say what is left out.",
    "no_such_audio": "Use an Audio number the chat has, a library audio id, or \"$N\" of a save_file.",
    "no_such_document": "Use a document number the chat has (The chat's documents).",
    "documents_too_long": "These documents hold more text than one create reads (120k characters). The user "
                          "asked for one post: create nothing, say why and ask if they want one per document. Else "
                          "one create per document, its `documents` naming it, and say so.",
    "replace_one_post": "replace names an image on ONE target. An image the chat has as a photo: redo_of it, with every "
                        "post named in targets, no replace.",
    "post_holds_image": "These posts hold an image. Their words ask to replace, redo or change it: redo_of (or, on "
                        "one target, replace and part) as listed, fresh for another subject. Anything else, another "
                        "image for the post too, is one more beside it: add true; the old one stays.",
    "needs_settings_text": "set_instructions: name the section and give its whole text after the change.",
    "needs_handle": "Name the account by its id.",
    "needs_on_off": "voice_on: true or false, as the user asks.",
    "needs_skill": "Name the skill by its slug from get_my_settings.",
    "needs_skill_text": "A new skill needs skill_name and skill_instructions.",
    "needs_element": "Name the item by its slug from get_my_settings (part elements).",
    "not_the_named_one": "The message names another (named): change that one, or ask which they mean.",
    "other_command": "The user typed this new command for something else, or another for this item: give this item's "
                     "own (@ for an element, / for a skill), or ask which they mean.",
    "named_left_out": "The message also names these (named) and no action here is about them. Call again with an "
                      "action for each one it asks to change or delete, every other action kept; if it only uses or "
                      "mentions them, call again with the same actions. One you can't do: say so by its command.",
    "needs_element_text": "A new element needs element_name, and element_text, element_photos or library_file.",
    "needs_element_change": "Send what changes: element_name, new_slug, element_category, element_text or "
                            "element_photos.",
    "needs_element_category": "A new element with files needs element_category: character, prop, location, brand, "
                              "voice or other. Not clear from the message: ask the user what it is.",
    "needs_instruction": "Say what to change in instruction (or name the media change).",
    "media_one_post": "A media change names one post: one edit action per post.",
    "format_no_media": "A format changes only the text: the media change is its own edit action.",
    "format_no_replaces": ("A format never replaces a post: a board post is formatted in place by edit mode "
                           "format on it; create source format puts the user's pasted text on the board as a "
                           "new post, no replaces."),
    "media_per_network": ("A post's media goes to all its accounts; there is no per-network media. Other media for "
                          "one network: take its account off this post (schedule set_accounts, accounts_mode "
                          "remove) and create a post for it (create, networks: [it], its photos, a brief from "
                          "this post's text)."),
    "alt_not_theirs": "alt_text is the user's own words for it, copied exactly; leave it empty to have it written.",
    "takes_saved_draft": ("The post it replaces is a saved draft: the new version takes that draft over, and `place` would "
                          "leave it undated. Call again with `place` left out of this create and a schedule action "
                          "right after it on \"$N\", N this create's place: op schedule with the time they gave, or "
                          "op next_slot for a free slot."),
    "takes_scheduled_post": ("The post it replaces is already scheduled: the new version takes its place on the calendar, at "
                             "its time, and `place` would not move it. Call again with `place` left out of this create. "
                             "They gave a time: a schedule action right after it on \"$N\", N this create's place, op "
                             "schedule with that exact at. They gave none (the next free slot): no schedule action, and "
                             "`message` says plainly it keeps its time; next_slot moves nothing here."),
    "takes_saved_posts": ("Some of the posts replaced are saved already (saved; scheduled: at their own times too): their new "
                          "versions take those over, and `place` would leave them as they are. Call again with `place` "
                          "left out. A time of its own for each: one create per post, count 1, with only its own post in "
                          "replaces, and after each a schedule action on that create's \"$N\" with that post's own at. "
                          "One time for all: one schedule action on this create's \"$N\". op next_slot only for a post "
                          "not in scheduled; one there with no exact time given keeps its time, and `message` says so."),
    "text_not_found": "my_text must be the user's own words copied exactly (or the first and last words of a "
                      "long text as my_text_start / my_text_end), from their message or a chat document the "
                      "create's `documents` names.",
    "unknown_model": "Not a model they can write with (available). Run nothing: tell the user, name the available "
                     "ones and ask. Never another one, or none, in its place.",
    "unknown_image_model": "Not an image model here (available). Run nothing: tell the user, name the available ones "
                           "and ask. Never another one, or none, in its place.",
    "unknown_post_type": "Not a post type here (available): tell the user and ask, or leave post_type out and put "
                         "what they ask in brief.",
    "parts_by_agent": "A named model rewords parts only: rewrite true, edit ops with empty text, no fragment, "
                      "their_words or char_limit. For any other part change, tell the user the model can't be chosen.",
    "link_not_sent": "Use a link the user sent in this chat, or one a connector's result in this chat gave (its ref).",
    "no_link": "source=link needs the link the user sent.",
    "nothing_to_combine": "combine needs two or more posts in replaces.",
    "open_needs_cal": "open puts a calendar post on the board: name it by its cal: ref.",
    "needs_run_id": "cancel_refresh: give the run_id get_account_data listed for the running refresh.",
    "needs_link": "attach_url: give the link to the file the user sent.",
    "needs_account_or_none": "set_default_account: name the account by its id, or \"none\" to clear it.",
    "needs_model": "set_default_model: give model_kind and the model's name, or \"default\".",
    "unknown_default_model": "Not a model of that kind here (available). Change nothing: tell the user, name the "
                             "available ones and ask.",
    "needs_change": "Send what changes: times to add or remove, clear, defaults, on, or a finisher field.",
    "bad_time": "A time is 'HH:MM', 24-hour.",
    "needs_plug_change": "Send what changes: min_likes (0 removes it), within_hours, reply or repost.",
    "bad_choice_name": "The name is 1-50 characters.",
    "not_creatable": "That account's setting takes no new choice here (get_post_setup's can_make lists those): "
                     "tell the user it cannot be made, never pretend it was.",
    "which_account": "Several accounts take it: name the account the user means, or ask which.",
    "network_not_available": "That network is not open to this user (not in their Add channel): tell them it "
                             "isn't available to them yet; never offer to connect it.",
    "bad_choice_ref": "A set_settings value \"$N\" names an earlier choice action of this call for the same key.",
    "needs_folder": "Name the folder by its id from get_my_settings part \"media\" (\"$N\": one an earlier save_folder of "
                    "this call makes).",
    "needs_folder_name": "save_folder: give the folder's name.",
    "needs_files": "update_files: give the library file ids from get_my_settings part \"media\".",
    "needs_file_change": "update_files: send what changes: folder, before/after, keep_in_library, name or alt_text.",
    "one_file_name": "name is one file's: one update_files action per file.",
    "one_file_alt": "alt_text is one file's: one update_files action per file.",
    "library_alt_not_theirs": "alt_text is the user's own words for it, copied exactly; ask them for the text.",
    "needs_settings_change": "settings: send default_folder or a period (drafts_days, published_days, library_days).",
    "needs_photos": "save_photos: give the chat photo numbers.",
    "needs_file_refs": "save_file: give the refs a connector's result lists (1a2b3c4d:2).",
    "bad_file_ref": "A save_file ref is the <8 hex>:<n> a connector's result lists, as written there.",
    "bad_library_file_ref": "\"$N\" in library_file names an earlier library save_file or audio action of this call.",
    "needs_feed": "Name the feed by its feed_id from get_my_settings part \"feeds\".",
    "needs_feed_link": "create: give the feed's link the user sent.",
    "needs_feed_change": "update: send what changes: accounts, mode, name or on.",
    "needs_set": "Name the Set in set (get_my_settings part \"sets\"); a new one takes name and accounts.",
    "set_post_alone": "A post is saved as a Set as it is: target and name alone. Change the Set in an action after it.",
    "needs_label": "Name the label by its id or name from get_my_settings part \"labels\".",
    "needs_label_name": "save, new: give its name, as the user names it (or ask them for one).",
    "needs_label_change": "save of an existing label: send name and/or color.",
    "needs_switch": "Send the switches the user asks to turn on or off.",
    "needs_report": "Write the report for the team, 10 to 5,000 characters, from what the user said.",
    "bad_folder_ref": "\"$N\" names an earlier library save_folder action of this call (N: its number).",
    "needs_sent_text": "edit: give part 1's whole new text; comment: the comment's text.",
    "comment_delay": "delay_minutes is 0 (at once) to 120. Later than that can't be done: tell the user.",
    "already_out": "This post already went out on every account of it: its parts here are not the live post, and a "
                   "change to them reaches no one. Something to add under the live post (a link, a comment, now or "
                   "later): published comment. Its live text: published edit. A new version to publish: create.",
    "not_allowed_here": "A request by an app only writes new posts and changes its own drafts or those of the request it "
                        "replies to ($N, or their board number): leave this out and say it isn't done here.",
    "own_posts_only": "Only a draft this request or the one it replies to made can be changed, and only this request's "
                      "own new posts ($N) saved or scheduled: leave this out and say it isn't done here.",
    "image_needs_post": "Name in targets the post the image is for.",
    "image_is_asked": "The app asked for an image: add an image action for the post.",
    "no_ai_images": "No AI image can be made in this request: leave it out (slides: slide_media text) and say so.",
    "schedule_last": "A scheduled post takes no more changes: put this action before the one that schedules it.",
    "count_is_set": "The app set how many posts: make the creates' counts add up to total.",
    "accounts_are_set": "The app chose the accounts: leave this out.",
    "split_by_media": "A post's media is shared by all its networks, and `picture` networks (need a picture or video) "
                      "can't go out as text: when the user asked no picture, make one create for the `text` networks "
                      "and its own for the picture ones (networks named in each; Pinterest its own), and your message "
                      "offers their picture (a carousel, a photo) with its price. Asked for pictures: give this "
                      "create its image or slides instead.",
    "video_network_needs_video": "`video` networks take only a video: leave them out of this create, and your message "
                                 "says a text post was asked for a video network and offers to write a script and "
                                 "make a short video (a `video` action only when they ask for one).",
    "sent_text_not_theirs": "their_words: text must be the user's own words, copied exactly; else their_words false.",
}


def error(action: int, field: str, code: str, **extra) -> dict:
    return {"action": action, "field": field, "code": code,
            "hint": HINTS[code], **extra}


def board_ids(state: Any) -> list[str]:
    return [str(p.get("id")) for p in state.get("posts") or [] if p.get("id")]


def resolve_board_ref(state: Any, ref: Any) -> tuple[Optional[str], Optional[str]]:
    """(board post id, None) for ``"2"`` / ``"id:<board id>"``; (None, code) otherwise."""
    text = str(ref or "").strip()
    ids = board_ids(state)
    if text.startswith(("cal:", "$")):
        return None, "unsupported_ref"
    if text.startswith("id:"):
        pid = text[3:].strip()
        return (pid, None) if pid in ids else (None, "unknown_ref")
    if text.isdigit() and 1 <= int(text) <= len(ids):
        return ids[int(text) - 1], None
    return None, "unknown_ref"


def ref_kind(ref: Any) -> str:
    """"board", "cal" or "made" (``$N``)."""
    text = str(ref or "").strip()
    return "cal" if text.startswith("cal:") else "made" if text.startswith("$") else "board"


def check_ref(state: Any, ref: Any, n: int, actions: list) -> Optional[str]:
    """The refusal code of target ``ref`` in action ``n`` (1-based), else None. A ``cal:`` id is
    checked for its form here and for its owner when it runs (``refs.open_calendar_post``)."""
    text = str(ref or "").strip()
    kind = ref_kind(text)
    if kind == "cal":
        return None if _UUID.match(text[4:].strip()) else "unknown_ref"
    if kind == "made":
        number = text[1:]
        if not number.isdigit() or not 1 <= int(number) < n or actions[int(number) - 1].kind not in MAKES_POSTS:
            return "bad_ref"
        return None
    return resolve_board_ref(state, text)[1]


def check_many_posts(actions: list) -> list[dict]:
    """An action on one post whose ``$N`` is a create of several: they would be written and billed, then this step
    said no such post was found. The hint asks one create per post only when all of it fits the call's actions."""
    found = []
    for n, action in enumerate(actions, 1):
        ref = str(getattr(action, "target", "") or "").strip()
        if action.kind not in ONE_POST or getattr(action, "op", "") == "use_version" or ref_kind(ref) != "made":
            continue  # a chat photo's version goes on every post named (``check_media``)
        number = int(ref[1:]) if ref[1:].isdigit() else 0
        made = actions[number - 1] if 1 <= number < n else None
        if isinstance(made, CreateAction) and made.count > 1 and not made.combine:
            found.append((n, number))
    needed = len(actions) + sum((actions[number - 1].count - 1) * (1 + sum(m == number for _n, m in found))
                                for number in {m for _n, m in found})
    code = "many_posts" if needed <= MAX_ACTIONS else "many_posts_full"
    return [error(n, "target", code, ref=f"${number}") for n, number in found]


def _network_cap(network: str) -> Optional[int]:
    from app.services.networks.catalog import WRITING_ONLY_LIMITS
    from app.services.networks.registry import PROVIDERS

    if network == "x":
        return X_PAID_LIMIT
    provider = PROVIDERS.get(network)
    if provider is not None:
        return int(provider.text.limit)
    limit = WRITING_ONLY_LIMITS.get(network)
    return int(limit) if limit else None


def _user_texts(state: Any, earlier: list[str]) -> list[str]:
    return [str(state.get("_turn_message") or ""), *earlier]


def user_span(texts: list[str], copy: str) -> Optional[str]:
    """The user's own text that ``copy`` copies — the span of one of ``texts`` holding its characters in
    order, only the spaces between them and their case free — exactly as the user wrote it (punctuation,
    dashes and line breaks theirs); None when no text holds it (a dash or a word changed)."""
    words = (copy or "").split()
    if not words:
        return None
    pattern = re.compile(r"\s+".join(re.escape(w) for w in words), re.IGNORECASE)
    for text in texts:
        found = pattern.search(text or "")
        if found:
            return found.group(0)
    return None


def _in_user_text(texts: list[str], copy: str) -> bool:
    return user_span(texts, copy) is not None


def _own_documents(state: Any, action: CreateAction, documents: Optional[dict[int, str]]) -> list[str]:
    """The text of the chat documents this own-text create copies from (its ``documents``, else this message's:
    ``chat_documents.create_numbers``), out of ``documents`` (``chat_documents.own_text_documents``)."""
    if not documents or action.source not in ("my_text", "format"):
        return []
    from app.agents.graph.pipeline.chat_documents import create_numbers

    return [documents[d] for d in create_numbers(state, list(action.documents)) if documents.get(d)]


def exact_copies(state: Any, actions: list, earlier: list[str],
                 documents: Optional[dict[int, str]] = None) -> list[dict]:
    """The batch as stored: each copy of the user's text (a create's ``my_text``, an edit's ``replace``
    text, a choice's ``name``) replaced by the user's own span (:func:`user_span`), so the writer and the kept-words check read
    their characters, never the agent's retyping (qa C1 round 1: "—" saved as "-")."""
    texts = _user_texts(state, earlier)
    out = []
    for action in actions:
        dump = action.model_dump()
        if isinstance(action, CreateAction) and action.my_text.strip():
            own = [*texts, *_own_documents(state, action, documents)]
            dump["my_text"] = user_span(own, action.my_text) or action.my_text
        if isinstance(action, EditAction) and action.mode == "replace":
            dump["instruction"] = user_span(texts, action.instruction) or action.instruction
        if isinstance(action, ChoiceAction) and action.name.strip():  # a new choice's name: their characters
            dump["name"] = user_span(texts, action.name.strip()) or action.name
        if isinstance(action, ThreadAction):
            for op, kept in zip(action.ops, dump["ops"]):
                if op.their_words and op.text.strip():
                    kept["text"] = user_span(texts, op.text) or op.text
        out.append(dump)
    return out


def check_accounts(state: Any, n: int, action: AccountsAction) -> list[dict]:
    """An accounts action (the chat's default for new posts): accounts or networks named, each known."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import canonical_platform, destination_platforms

    out: list[dict] = []
    if not (action.accounts or action.networks):
        return [error(n, "accounts", "needs_accounts")]
    for name in action.networks:
        if (canonical_platform(name) or "") not in destination_platforms():
            out.append(error(n, "networks", "unknown_network", network=name))
    known = {str(a.get("id")) for a in connected_accounts(state)}
    return out + [error(n, "accounts", "unknown_account", account=i) for i in action.accounts if str(i) not in known]


def _lacks_ideas(action: CreateAction) -> bool:
    """Several new posts on one subject without one distinct idea each (``post_ideas``). A redo of board posts,
    the user's own words kept, posts on their own subjects and a post per photo take none."""
    from app.agents.graph.pipeline.post_ideas import distinct_ideas, own_topics

    return (1 < action.count <= MAX_POSTS and action.source != "format" and not action.keep_wording
            and not action.replaces and not action.photos_each and not own_topics(action.post_topics, action.count)
            and not distinct_ideas(action.angles, action.count))


def _saved_replaced(state: Any, action: CreateAction) -> dict[str, dict]:
    """``{ref: board post}`` of the saved posts a redo asked onto the calendar replaces; none for a deck."""
    if action.place is None or not action.place.publish or action.place.where == "drafts":
        return {}
    if action.slides and action.slide_media != "text":
        return {}
    return {str(ref): post for ref in action.replaces
            if (post := _board_post(state, ref)) and post.get("saved_draft_id")}


async def saved_states(state: Any, actions: list) -> dict[str, str]:
    """``{board post id: its draft's state}`` (``regeneration.entry_states``) of every post :func:`_place_on_saved`
    asks about, read off the event loop in the reader's own session; nothing read when there is none."""
    from app.agents.graph.pipeline.regeneration import entry_states
    from app.services.loop_safe_locks import run_off_loop

    posts = {str(post["id"]): dict(post) for action in actions if isinstance(action, CreateAction)
             for post in _saved_replaced(state, action).values()}
    if not posts:
        return {}
    try:
        return await run_off_loop(entry_states, {"_user_id": state.get("_user_id")}, list(posts.values()))
    except Exception:  # the database blinked: each is taken for a draft
        logger.exception("[GRAPH:v2] the replaced posts' drafts not read")
        return {}


def _place_on_saved(state: Any, n: int, action: CreateAction, states: dict[str, str]) -> list[dict]:
    """A redo asked onto the calendar whose replaced post is saved: the new version is written onto that draft
    (``regeneration.carry_entries``) and never placed again, so its time was dropped. The way that keeps it is a
    ``schedule`` of the new post. A draft that went out, failed or is gone is not taken over, nor is one by a deck.
    ``states``: :func:`saved_states`; a post it does not name is taken for a draft."""
    from app.agents.graph.pipeline.regeneration import SETTLED_STATES

    saved = {ref: states.get(str(post["id"]), "") for ref, post in _saved_replaced(state, action).items()}
    saved = {ref: read for ref, read in saved.items() if read not in (*SETTLED_STATES, "gone")}
    scheduled = [ref for ref, read in saved.items() if read in ("queued", "scheduled")]
    if not saved:
        return []
    if action.count > 1 or (len(action.replaces) > 1 and not action.combine):
        return [error(n, "place", "takes_saved_posts", saved=list(saved), scheduled=scheduled)]
    return [error(n, "place", "takes_scheduled_post" if scheduled else "takes_saved_draft")]


def _create_networks(state: Any, action: CreateAction) -> list[str]:
    """The networks create ``action`` writes for: the ones it names, else the chat's ("Write for") accounts'."""
    from app.agents.graph.pipeline.post_accounts import chat_accounts
    from app.agents.shared.networks import canonical_platform

    if action.networks:
        return [p for p in (canonical_platform(x) for x in action.networks) if p]
    return [p for p in (canonical_platform(a[1]) for a in chat_accounts(state)) if p]


def _media_planned(n: int, action: CreateAction, actions: list) -> tuple[bool, bool]:
    """``(any media, a video)`` create ``n`` gets this call: its own photos (a chat video among them may be one),
    image or drawn/photo slides, or an ``image`` or ``video`` action of the call on its posts ("$n")."""
    ref = f"${n}"
    video = bool(action.photos) or any(
        getattr(other, "kind", "") == "video" and str(getattr(other, "target", "") or "") == ref for other in actions)
    picture = (action.image is not None or (bool(action.slides) and action.slide_media in ("draw", "photos"))
               or any(isinstance(other, ImageAction) and ref in [str(t) for t in other.targets] for other in actions))
    return video or picture, video


def check_media_groups(state: Any, n: int, action: CreateAction, actions: list) -> list[dict]:
    """A post for networks that need different media (``pipeline/network_groups``): a
    video-only network beside others with no video planned for the post is refused (no text or picture post
    there), and so are text and picture networks on one post with no media planned (its media is shared). A redo
    keeps its posts' accounts; a Set its own; one network named alone is the user's to ask."""
    from app.agents.graph.pipeline.network_groups import PICTURE, TEXT, VIDEO, by_group
    from app.agents.shared.networks import network_name

    if action.replaces or action.set:
        return []
    groups = by_group(_create_networks(state, action))
    if sum(len(v) for v in groups.values()) < 2:
        return []
    media, video = _media_planned(n, action, actions)

    def names(group: str) -> list[str]:
        return [network_name(p) for p in groups.get(group, [])]

    out = []
    if groups.get(VIDEO) and not video:
        out.append(error(n, "networks", "video_network_needs_video", video=names(VIDEO)))
    if groups.get(TEXT) and groups.get(PICTURE) and not media:
        out.append(error(n, "networks", "split_by_media", text=names(TEXT), picture=names(PICTURE)))
    return out


def check_create(state: Any, n: int, action: CreateAction, earlier: list[str],
                 documents: Optional[dict[int, str]] = None, states: Optional[dict[str, str]] = None) -> list[dict]:
    """The refusals of create action ``n`` (1-based); [] when it may run. ``documents``: the text of the chat documents an
    own-text create may copy from (``chat_documents.own_text_documents``); ``states``: :func:`saved_states`."""
    from app.agents.graph.agent_v2.named_settings import check_image_settings, check_post_type, check_text_model
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.agents.graph.pipeline.source_span import source_span
    from app.agents.shared.networks import canonical_platform, destination_platforms

    out: list[dict] = []
    if not 1 <= action.count <= MAX_POSTS:
        out.append(error(n, "count", "bad_count"))
    if _lacks_ideas(action):
        out.append(error(n, "angles", IDEAS_CODE))
    for ref in action.replaces:
        if resolve_board_ref(state, ref)[1]:
            out.append(error(n, "replaces", resolve_board_ref(state, ref)[1], ref=ref))
    if action.combine and len(action.replaces) < 2:
        out.append(error(n, "combine", "nothing_to_combine"))
    if action.source == "format" and action.replaces:
        out.append(error(n, "replaces", "format_no_replaces"))
    out += _place_on_saved(state, n, action, states or {})

    texts = _user_texts(state, earlier)
    if action.source in ("my_text", "format"):
        own = [*texts, *_own_documents(state, action, documents)]  # their message, or a document of theirs
        if action.my_text.strip():
            if not _in_user_text(own, action.my_text):
                out.append(error(n, "my_text", "text_not_found"))
        elif not any(source_span(t, action.my_text_start, action.my_text_end) for t in own):
            out.append(error(n, "my_text_start", "text_not_found"))
    if action.source == "link":
        from app.agents.graph.pipeline.source_request import turn_url

        url = action.url.strip() or turn_url(state, state.get("_turn_message") or "") or ""
        if not url:
            out.append(error(n, "url", "no_link"))
        elif not _in_user_text(texts, url):
            out.append(error(n, "url", "link_not_sent"))
    # Any network the user named, in the chat's "Write for" or not: the post goes there.
    networks = [canonical_platform(x) or str(x) for x in action.networks if x]
    for name in networks:
        if name not in destination_platforms():
            out.append(error(n, "networks", "unknown_network", network=name))
    cap = min((c for c in map(_network_cap, networks) if c), default=None)
    out += [error(n, field, "over_network_limit", limit=cap)
            for field, limit in (("char_limit", action.char_limit), ("char_target", action.char_target))
            if limit is not None and cap is not None and limit > cap]

    live = {e["n"] for e in live_entries(state) if registry_kind(e) != "audio"}
    photos = [*action.photos, *((action.image.from_photos if action.image else []) or [])]
    for number in photos:
        if number not in live:
            out.append(error(n, "photos", "no_such_photo", photo=number))
    from app.services.chat_attachments import doc_registry

    documents = {e["n"]: int(e.get("chars") or 0) for e in doc_registry.live(state)}
    out += [error(n, "documents", "no_such_document", document=d) for d in action.documents if d not in documents]
    from app.agents.graph.pipeline.chat_documents import WRITER_CHARS

    # What the writers will read: the documents named, else this message's own (chat_documents.create_numbers) —
    # a create that drops `documents` still gets them.
    sent = set(doc_registry.this_turn_ids(state))
    used = set(action.documents) or {e["n"] for e in doc_registry.live(state) if str(e["id"]) in sent}
    if sum(documents.get(d, 0) for d in used) > WRITER_CHARS:
        out.append(error(n, "documents", "documents_too_long"))
    if action.image is not None:
        out += check_image_settings(state, n, action.image, "image.")
        if action.slides is None:
            out += _too_many_images(state, n, "image.prompts", action.image.prompts, action.image.from_photos)
    out += check_text_model(state, n, action) + check_post_type(state, n, action)
    if action.place is not None and action.place.where == "at" and action.place.at:
        out += named_zone.errors(n, action.place, "place.")
    return out


def _targets(state: Any, n: int, refs: list, actions: list, field: str = "targets") -> list[dict]:
    return [error(n, field, code, ref=ref) for ref in refs if (code := check_ref(state, ref, n, actions))]


def _accounts(state: Any, n: int, ids: list, field: str = "accounts") -> list[dict]:
    from app.agents.shared.connected_accounts import connected_accounts

    known = {str(a.get("id")) for a in connected_accounts(state)}
    return [error(n, field, "unknown_account", account=i) for i in ids if str(i) not in known]


def _board_post(state: Any, ref: Any) -> Optional[dict]:
    if ref_kind(ref) != "board":
        return None
    pid, code = resolve_board_ref(state, ref)
    return None if code else next((p for p in state.get("posts") or [] if str(p.get("id")) == pid), None)


def _other_networks(state: Any, ref: Any, network: str) -> bool:
    """The board post ``ref`` also goes to a network other than ``network``: its media, shared by all its
    accounts, cannot change for one of them (a Threads-only photo took X's video away)."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import canonical_platform
    from app.services.sessions.card_change import _accounts_of

    post = _board_post(state, ref)
    if post is None:
        return False
    platform = {str(a.get("id")): canonical_platform(a.get("platform")) for a in connected_accounts(state)}
    wanted = canonical_platform(network) or network
    return any(platform.get(str(cid)) not in (None, wanted) for cid in _accounts_of(state, post))


def _part(state: Any, n: int, ref: Any, part: int, actions: list) -> list[dict]:
    """``no_such_part`` for media named onto a thread part the board post does not have (a ``$N`` or ``cal:`` post,
    or one an earlier thread action of the call re-parts, is checked when it runs: the attach refuses a part its
    card post lacks)."""
    from app.agents.tools.post_core import current_parts

    if any(isinstance(a, ThreadAction) and str(a.target).strip() == str(ref).strip() for a in actions[:n - 1]):
        return []
    post = _board_post(state, ref) if part > 1 else None
    if post is not None and part > len(current_parts(post)):
        return [error(n, "part", "no_such_part", part=part, parts=len(current_parts(post)))]
    return []


def _connector_link(state: Any, url: str) -> bool:
    """A link this chat's own connector calls answered, or its ref (resolved again, from the call log, when it
    runs: ``media_data_adapters``)."""
    from app.agents.graph.agent_v2.library_save_file import is_ref
    from app.agents.tools.tool_connectors_toolset import connector_link

    return is_ref(url) or connector_link(state, url) is not None


def _saved_file_ref(value: Any) -> Optional[int]:
    from app.agents.graph.agent_v2.library_save_file import file_ref

    return file_ref(value)


def check_edit(state: Any, n: int, action: EditAction, actions: list, earlier: list[str]) -> list[dict]:
    from app.agents.graph.agent_v2.edit_adapters import has_media
    from app.agents.graph.agent_v2.named_settings import check_text_model
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.agents.shared.turn_quotes import exact_span_this_turn

    out = _targets(state, n, action.targets, actions)
    media = has_media(action)
    if action.mode == "format" and media:
        out.append(error(n, "mode", "format_no_media"))
    elif not action.instruction.strip() and not media and action.mode != "format":
        out.append(error(n, "instruction", "needs_instruction"))
    if media and len(action.targets) != 1:
        out.append(error(n, "targets", "media_one_post"))
    if (saved := _saved_file_ref(action.library_file)) is not None:
        other = actions[saved - 1] if 1 <= saved < n else None
        if not (isinstance(other, LibraryAction) and other.op == "save_file") and getattr(other, "kind", "") != "audio":
            out.append(error(n, "library_file", "bad_library_file_ref"))
    if media and action.part > 1:
        out += _part(state, n, action.targets[0], action.part, actions)
    if media and action.network.strip() and _other_networks(state, action.targets[0], action.network):
        out.append(error(n, "network", "media_per_network", network=action.network))
    live = {e["n"] for e in live_entries(state) if registry_kind(e) != "audio"}
    out += [error(n, "photos", "no_such_photo", photo=p) for p in action.photos if p not in live]
    if action.alt_text.strip() and exact_span_this_turn(state, action.alt_text.strip()) is None:
        out.append(error(n, "alt_text", "alt_not_theirs"))
    if action.mode == "replace" and not _in_user_text(_user_texts(state, earlier), action.instruction):
        out.append(error(n, "instruction", "text_not_found"))
    if action.mode == "translate" and not action.language.strip():
        out.append(error(n, "language", "needs_language"))
    return out + check_text_model(state, n, action)


def _all_out(state: Any, post: dict) -> bool:
    """Every account of the board post took it already (``nodes.BOARD_LOCKS_KEY``): it is live, no draft any more."""
    from app.agents.graph.agent_v2.nodes import BOARD_LOCKS_KEY
    from app.services.sessions.card_change import _accounts_of

    locks = (state.get(BOARD_LOCKS_KEY) or {}).get(str(post.get("id"))) or {}
    out = {cid for cid, lock in locks.items() if lock.get("lock") == "published"}
    return bool(out) and set(map(str, _accounts_of(state, post))) <= out and len(out) == len(locks)


def check_thread(state: Any, n: int, action: ThreadAction, actions: list, earlier: Optional[list[str]] = None,
                 ) -> list[dict]:
    """Part ops need a thread: on a single post only ``add`` (it becomes a thread); each op's part is one the
    thread has once the ops before it ran (``edit_adapters.part_ops``; a ``$N`` or ``cal:`` post is checked when
    it runs); a part the user wrote is their words, copied exactly. The parts are measured on the accounts the
    batch's earlier ``set_accounts`` of the post leave it (``thread_accounts``)."""
    from app.agents.graph.agent_v2.edit_adapters import PartsError, part_ops
    from app.agents.graph.agent_v2.named_settings import check_text_model
    from app.agents.graph.agent_v2.thread_accounts import no_threads, not_for_all, with_accounts_set
    from app.agents.tools.post_core import current_parts

    out = _targets(state, n, [action.target], actions, "target")
    post = _board_post(state, action.target)
    texts = _user_texts(state, earlier or [])
    for op in action.ops:
        writer_writes = op.op == "edit" and action.rewrite and action.char_limit is None
        fragment = op.op == "edit" and bool(op.fragment.strip())  # its text may be "": the piece taken out
        if op.op in ("add", "edit") and not op.text.strip() and not writer_writes and not fragment:
            out.append(error(n, "ops.text", "needs_text"))
        elif op.their_words and op.op in ("add", "edit") and op.text.strip() and not _in_user_text(texts, op.text):
            out.append(error(n, "ops.text", "part_not_theirs"))
    if post is not None and _all_out(state, post):
        return [error(n, "target", "already_out")]
    if post is not None:
        parts = [str(p) for p in current_parts(post)]
        try:
            planned, fixed = part_ops(action.ops, len(parts), parts)
        except PartsError as exc:
            out.append(error(n, "ops", exc.code, op=exc.step, parts=len(parts)))
        else:
            view = with_accounts_set(state, post, actions[:n - 1]) if not out else state
            if not out:
                out += no_threads(view, n, action, str(post.get("id")), planned)
            if not out:
                out += not_for_all(state, view, n, action, str(post.get("id")), len(parts), planned)
            if not out:
                from app.agents.graph.agent_v2.edit_adapters import plan_of
                from app.agents.graph.pipeline.network_rules import delay_refusal

                if reason := delay_refusal(view, plan_of(action, str(post.get("id")), planned)):
                    out.append(error(n, "ops", "no_part_delay", reason=reason))
            if not out:
                out += _words_changed(view, n, action, str(post.get("id")), parts, planned, fixed)
            if not out:
                out += _over_part_cap(view, n, action, str(post.get("id")), planned)
            # A split that adds a part's text and leaves that part whole says it twice (qa D1: "split post 2 into 3
            # parts" kept part 1 whole and added copies of its end).
            changed = {op["index"] for op in planned if op["action"] in ("edit", "remove")}
            kept = [" ".join(str(p).split()) for i, p in enumerate(parts, 1) if i not in changed]
            for op in planned:
                text = " ".join(str(op.get("content") or "").split())
                if op["action"] == "add" and len(text) >= 20 and any(text in k for k in kept):
                    out.append(error(n, "ops", "split_repeats"))
                    break
    return out + check_text_model(state, n, action)


#: The changed words a ``words_changed`` refusal names, at most.
CHANGED_WORDS_LISTED = 8


def _words_changed(state: Any, n: int, action: ThreadAction, post_id: str, parts: list[str], planned: list[dict],
                   fixed: list[int]) -> list[dict]:
    """``words_changed`` when the plan ``run_thread`` would hand ``thread_apply`` drops words of the post with
    ``rewrite`` false — the same check (``thread_kept_words.changed_words``) on the same plan, the parts the user's ask
    fixes (their words, a fragment spliced) exempt — so the agent fixes it this turn, never a dead end at apply
    (e.g. "in part 2 rewrite point 1" refused after the batch was accepted). Holds: "add a link to each
    part" never fixes the user's typos unasked; it is refused here with the way out."""
    from app.agents.graph.agent_v2.edit_adapters import plan_of
    from app.agents.graph.pipeline.kept_words import missing_words
    from app.agents.graph.pipeline.thread_kept_words import changed_words

    if action.rewrite:
        return []
    missing = changed_words(_as_run(state), plan_of(action, post_id, planned), {post_id: fixed}).get(post_id)
    if not missing:
        return []
    lost = set(missing)
    named = sorted({op["index"] for op in planned if op["action"] == "edit" and op["index"] not in fixed
                    and lost & set(missing_words(parts[op["index"] - 1], [op["content"]]))})
    return [error(n, "ops", "words_changed", parts=named,
                  words=list(dict.fromkeys(missing))[:CHANGED_WORDS_LISTED])]


def _as_run(state: Any) -> dict:
    """``state`` as the executor runs an action on it (its plan never re-planned), for the checks that measure the
    plan as ``thread_apply`` will."""
    from app.agents.shared.constants import NO_REPLAN_KEY

    return {**(state.to_dict() if hasattr(state, "to_dict") else dict(state)), NO_REPLAN_KEY: True}


def _over_part_cap(state: Any, n: int, action: ThreadAction, post_id: str, planned: list[dict]) -> list[dict]:
    """A part this plan leaves over its cap, by the same ``thread_caps.cap_violations`` on the same plan as
    ``thread_apply``'s, which re-plans nothing in v2. No length asked (``over_part_cap``): a part it writes (a merge,
    an edit, an added part) over its network's per-part limit with ``rewrite`` false — fitting it changes the user's
    words, which the kept-words guard refuses ("merge the last two parts" came to 292 on X's 280 and ended
    "Your thread is unchanged"), so the agent asks the user; a rewrite is the cap step's to cut. A length the user
    asked (``over_asked_cap``): any part of the action's post over it, written or left standing — the
    agent writes it within the cap this turn; :data:`STILL_OVER_CODE` when it did and counted wrong."""
    from app.agents.graph.pipeline import thread_caps
    from app.agents.graph.agent_v2.edit_adapters import plan_of
    from app.agents.shared.networks import network_name
    from app.agents.tools.post_core import current_parts

    state, plan = _as_run(state), plan_of(action, post_id, planned)
    asked = action.char_limit is not None
    scope = thread_caps.requested_scope(state, plan)
    if asked and scope is None or not asked and action.rewrite:
        return []
    plan = thread_caps.drop_noop_edits(state, plan)
    over = [v for v in thread_caps.cap_violations(state, plan, scope, None)
            if asked or v.written and not v.requested]
    if not over:
        return []
    listed = [{"part": v.part or "new", "length": v.length, "cap": v.cap,
               **({"aim": thread_caps.aim(v.cap)} if asked else {"network": network_name(v.platform, "its network")})}
              for v in over]
    if not asked:
        return [error(n, "ops", "over_part_cap", over=listed)]
    # What the cap step can cut itself (``thread_shorten``): the plan's own text, where the kept-words guard lets it.
    post = next(p for p in state.get("posts") or [] if str(p.get("id")) == post_id)
    cut = thread_caps.cut_parts(state, plan, post_id, current_parts(post))
    written = all(v.written and (action.rewrite or v.part in cut) for v in over)
    return [error(n, "ops", STILL_OVER_CODE if written else "over_asked_cap", over=listed)]


def _title(state: Any, n: int, change: Any) -> list[dict]:
    """A title over its network's limit goes back to the agent, which shortens it and says so."""
    from app.agents.graph.pipeline.network_titles import rules_for
    from app.agents.graph.pipeline.schedule_settings_ops import parsed_value
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import canonical_platform, network_name

    value = parsed_value(change.value)
    if not isinstance(value, str):
        return []
    platforms = {str(a.get("id")): a.get("platform") for a in connected_accounts(state)}
    named = [platforms.get(str(c)) for c in change.accounts] or (
        [canonical_platform(change.network)] if change.network.strip() else list(platforms.values()))
    rules = [r for r in rules_for(named) if r.field == change.key and r.max_chars and len(value) > r.max_chars]
    return [error(n, "settings.value", "title_too_long", network=network_name(r.platform), limit=r.max_chars,
                  length=len(value)) for r in rules[:1]]


def check_schedule(state: Any, n: int, action: ScheduleAction, actions: list) -> list[dict]:
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.agents.graph.pipeline.schedule_settings_ops import community_id_from
    from app.agents.shared.networks import canonical_platform, destination_platforms

    out = _targets(state, n, action.targets, actions)
    if action.op in ("schedule", "move", "retry", "duplicate") and action.at:
        out += named_zone.errors(n, action)
    if action.op == "move" and not action.at:
        out.append(error(n, "at", "needs_time"))
    for name in action.networks:
        if (canonical_platform(name) or "") not in destination_platforms():
            out.append(error(n, "networks", "unknown_network", network=name))
    out += _accounts(state, n, action.accounts)
    if action.op == "set_accounts" and not (action.accounts_mode and (action.accounts or action.networks)):
        out.append(error(n, "accounts_mode", "needs_accounts"))
    if action.op == "set_settings" and not action.settings:
        out.append(error(n, "settings", "needs_settings"))
    for change in action.settings if action.op == "set_settings" else []:
        value = change.value.strip()
        if change.key == "community_id" and value not in ("null", "") \
                and community_id_from(value.strip('"')) is None:
            out.append(error(n, "settings.value", "needs_community_link"))
        out += _title(state, n, change)
        out += _accounts(state, n, change.accounts, "settings.accounts")
        if change.photo and change.photo not in {e["n"] for e in live_entries(state) if registry_kind(e) != "audio"}:
            out.append(error(n, "settings.photo", "no_such_photo", photo=change.photo))
    return out


def check_manage(state: Any, n: int, action: ManageAction, actions: list) -> list[dict]:
    if action.op in ("set_instructions", "set_voice", "save_skill", "delete_skill", "save_element",
                     "delete_element", "set_default_account"):
        return check_settings(state, n, action)
    if action.op == "set_default_model":
        from app.agents.graph.agent_v2.saved_models import check_default_model

        return check_default_model(n, action)
    if action.op in ("delete_forever", "disconnect"):
        # whichever post or account: the answer is where the user does it (manage_finalize's forever line, the
        # Channels link)
        return []
    out = [] if action.op == "undo" or action.targets else [error(n, "targets", "needs_target")]
    out += _targets(state, n, action.targets, actions)
    if action.op == "restore" and any(ref_kind(r) != "cal" for r in action.targets):
        out.append(error(n, "targets", "restore_needs_cal"))
    if action.op == "open" and any(ref_kind(r) not in ("cal", "board") for r in action.targets):
        out.append(error(n, "targets", "open_needs_cal"))
    return out


def check_settings(state: Any, n: int, action: ManageAction) -> list[dict]:
    """A change of the user's own settings, with what the op needs."""
    out: list[dict] = []
    if action.op == "set_instructions" and not (
            action.section and (action.text.strip() or action.section in PAGE_SECTIONS)):
        out.append(error(n, "text", "needs_settings_text"))
    if action.op == "set_instructions" and action.section == "account" and not action.account.strip():
        out.append(error(n, "account", "needs_handle"))
    account = action.account.strip()
    if action.op == "set_default_account" and not account:
        out.append(error(n, "account", "needs_account_or_none"))
    elif account and not (action.op == "set_default_account" and account.lower() == "none"):
        out += _account_id(state, n, account)
    if action.op == "set_voice" and action.voice_on is None:
        out.append(error(n, "voice_on", "needs_on_off"))
    if action.op == "delete_skill" and not action.skill.strip():
        out.append(error(n, "skill", "needs_skill"))
    if action.op == "save_skill" and not action.skill.strip() and not (
            action.skill_name.strip() and action.skill_instructions.strip()):
        out.append(error(n, "skill_instructions", "needs_skill_text"))
    if action.op == "save_skill" and action.skill_cover:
        from app.agents.graph.pipeline.photo_notes import live_entries

        if action.skill_cover not in {e["n"] for e in live_entries(state) if registry_kind(e) != "audio"}:
            out.append(error(n, "skill_cover", "no_such_photo", photo=action.skill_cover))
    if action.op in ("save_skill", "delete_skill"):
        out += _named_one(state, n, SKILL, "skill", action.skill, action.new_slug)
    if action.op in ("save_element", "delete_element"):
        out += _check_element(state, n, action)
        out += _named_one(state, n, ELEMENT, "element", action.element, action.new_slug)
    return out


def _named_one(state: Any, n: int, kind: str, field: str, ref: str, new_slug: str) -> list[dict]:
    """The item is one the message names by its command, when it names any, and its new command one typed for its
    kind (``turn_named``)."""
    named = named_instead(state, kind, ref, new_slug)
    out = [error(n, field, "not_the_named_one", named=named)] if named else []
    return out + ([error(n, "new_slug", "other_command")] if other_command(state, kind, new_slug) else [])


def named_left_out(state: Any, actions: list) -> list[dict]:
    """The saved items the message names that a batch changing others is not about (``turn_named.left_out``):
    said to the agent once a turn (``apply_tool``), which reads whether they are changed or only used."""
    named = left_out(state, [change_of(a.op, a) for a in actions if isinstance(a, ManageAction)])
    return [error(0, "actions", "named_left_out", named=named)] if named else []


def _check_element(state: Any, n: int, action: ManageAction) -> list[dict]:
    from app.agents.graph.pipeline.photo_notes import live_entries

    named = bool(action.element.strip())
    if action.op == "delete_element":
        return [] if named else [error(n, "element", "needs_element")]
    out: list[dict] = []
    audio = action.library_file.strip()
    content = (action.element_text or "").strip() or action.element_photos or audio
    if not named and not (action.element_name.strip() and content):
        out.append(error(n, "element_text", "needs_element_text"))
    if not named and (action.element_photos or audio) and action.element_category is None:
        out.append(error(n, "element_category", "needs_element_category"))
    changed = (action.element_name.strip() or action.new_slug.strip() or action.element_text is not None
               or action.element_category is not None or audio or action.element_voice is not None
               or action.element_places is not None or action.element_props is not None
               or action.element_characters is not None)
    if named and not changed and action.element_photos is None:
        out.append(error(n, "element_text", "needs_element_change"))
    if audio.isdigit() and int(audio) not in {e["n"] for e in live_entries(state) if registry_kind(e) == "audio"}:
        out.append(error(n, "library_file", "no_such_audio", audio=audio))
    live = {e["n"] for e in live_entries(state) if registry_kind(e) != "audio"}
    return out + [error(n, "element_photos", "no_such_photo", photo=p) for p in action.element_photos or [] if p not in live]


def _too_many_images(state: Any, n: int, field: str, prompts: list[str], photos: list[int]) -> list[dict]:
    """More images than a picture takes: photos alone (the draw keeps the first ones, ``image_offer_card.capped``, and
    the one the user asked for was the fourth), or with those a prompt's ``@slug`` elements bring (the draw
    refuses it whole, ``element_photos.for_image``): said to the agent here, which picks and says what is left out. An
    element's photo named too is one."""
    from app.agents.graph.agent_v2.elements_index import ELEMENTS_KEY
    from app.services.at_tokens import token_slugs
    from app.services.images.models import MAX_REFERENCES

    if len(set(photos)) > MAX_REFERENCES:
        return [error(n, field, "too_many_images", limit=MAX_REFERENCES)]
    saved = {i["slug"]: i for i in state.get(ELEMENTS_KEY) or [] if isinstance(i, dict) and i.get("slug")}
    for prompt in prompts:
        named = [saved[s] for s in token_slugs(prompt) if s in saved and saved[s].get("category") != "voice"]
        brought = sum(max(0, int(i.get("images") or 0) - len(set(i.get("photos") or []) & set(photos))) for i in named)
        if brought and brought + len(set(photos)) > MAX_REFERENCES:
            return [error(n, field, "too_many_images", limit=MAX_REFERENCES)]
    return []


def check_image(state: Any, n: int, action: ImageAction, actions: list) -> list[dict]:
    from app.agents.graph.agent_v2.named_settings import check_image_settings
    from app.agents.graph.pipeline.photo_notes import live_entries

    out = _targets(state, n, action.targets, actions)
    if action.part > 1:
        out += [e for target in action.targets for e in _part(state, n, target, action.part, actions)]
    if action.replace and len(action.targets) != 1:
        out.append(error(n, "replace", "replace_one_post"))
    out += check_image_settings(state, n, action)
    out += _too_many_images(state, n, "prompt", [action.prompt], [*action.from_photos, *action.example_photos])
    live = {e["n"] for e in live_entries(state) if registry_kind(e) != "audio"}
    from app.agents.graph.agent_v2.video_adapters import HINTS as VIDEO_HINTS, _makes_photo

    out += [{"action": n, "field": "from_images", "code": "no_such_image", "hint": VIDEO_HINTS["no_such_image"],
             "image": k} for k in action.from_images if not _makes_photo(actions, n, k)]
    return out + [error(n, "from_photos", "no_such_photo", photo=p)
                  for p in [*action.from_photos, *action.example_photos] if p not in live] + (
        [error(n, "redo_of", "no_such_photo", photo=action.redo_of)] if action.redo_of and action.redo_of not in live else [])


def _account_id(state: Any, n: int, account: str) -> list[dict]:
    """``unknown_account`` (the user's accounts listed with their ids) unless ``account`` is the id of one of the
    user's connected accounts; no handle or network word is read."""
    from app.agents.graph.agent_v2.account_reads import pick_account

    refused = pick_account(state, account)[1] if account.strip() else None
    return [error(n, "account", "unknown_account", account=account, accounts=refused["accounts"])] if refused else []


def check_media(state: Any, n: int, action: MediaAction, actions: list, earlier: list[str]) -> list[dict]:
    """A media action: one post; attach_url only a link the user sent (never one the agent found or made up),
    its alt text the user's own words."""
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.agents.shared.turn_quotes import exact_span_this_turn

    if action.op == "use_version":
        out = _targets(state, n, [*action.targets, *([action.target] if action.target.strip() else [])], actions)
        live = {e["n"] for e in live_entries(state) if registry_kind(e) == "photo"}
        return out + ([error(n, "photo", "no_such_photo", photo=action.photo)] if action.photo not in live else [])
    if not action.target.strip() and len(action.targets) == 1:
        action.target = action.targets[0]
    if not action.target.strip():
        return [error(n, "target", "media_one_post" if action.targets else "needs_target")]
    out = _targets(state, n, [action.target], actions, "target")
    if action.op == "attach_url":
        out += _part(state, n, action.target, action.part, actions)
        url = action.url.strip()
        if not url:
            out.append(error(n, "url", "needs_link"))
        elif not _in_user_text(_user_texts(state, earlier), url) and not _connector_link(state, url):
            out.append(error(n, "url", "link_not_sent"))
        if action.alt.strip() and exact_span_this_turn(state, action.alt.strip()) is None:
            out.append(error(n, "alt", "alt_not_theirs"))
    return out


def check_data(state: Any, n: int, action: DataAction) -> list[dict]:
    """A data action on an account of theirs; a paid one tells its price first, the adapter's rule."""
    out = _account_id(state, n, action.account)
    if action.op == "cancel_refresh" and not action.run_id.strip():
        out.append(error(n, "run_id", "needs_run_id"))
    return out


def check_posting_times(state: Any, n: int, action: PostingTimesAction) -> list[dict]:
    """An account's posting times and finisher change with something to change."""
    out = _account_id(state, n, action.account)
    sent = (action.add, action.remove, action.clear, action.defaults, action.on is not None,
            action.finisher_text is not None, action.finisher_on is not None,
            action.finisher_delay_minutes is not None, action.finisher_min_parts is not None)
    if not any(sent):
        out.append(error(n, "add", "needs_change"))
    for field, slots in (("add", action.add), ("remove", action.remove)):
        if any(not _CLOCK.match(slot.time.strip()) for slot in slots):
            out.append(error(n, field, "bad_time"))
    return out


def check_automation(state: Any, n: int, action: Any, actions: list) -> list[dict]:
    """A repeat or an Auto-plug: one post (a board post or a ``cal:`` one)."""
    out = _targets(state, n, [action.target], actions, "target")
    if isinstance(action, AutoPlugAction) and all(
            v is None for v in (action.min_likes, action.within_hours, action.reply, action.repost)):
        out.append(error(n, "min_likes", "needs_plug_change"))
    return out


def check_choice(state: Any, n: int, action: ChoiceAction) -> list[dict]:
    """A new choice of an account's setting, on an account
    whose network makes one (the provider's facts, ``choice_adapters.choice_account``)."""
    from app.agents.graph.agent_v2.choice_adapters import choice_account
    from app.services.networks.settings_models import ACCOUNT_CHOICE_LABEL_MAX

    out: list[dict] = []
    name = action.name.strip()
    if not 1 <= len(name) <= ACCOUNT_CHOICE_LABEL_MAX:
        out.append(error(n, "name", "bad_choice_name"))
    account, code = choice_account(state, action.account, action.key.strip())
    if account is None:
        field = "key" if code == "not_creatable" else "account"
        out.append(error(n, field, code, **({"account": action.account} if code == "unknown_account" else {})))
    return out


def check_choice_refs(n: int, action: ScheduleAction, actions: list) -> list[dict]:
    """A set_settings value ``"$N"`` names an earlier choice action of the batch, for the same key."""
    from app.agents.graph.agent_v2.choice_adapters import choice_ref

    out = []
    for change in action.settings if action.op == "set_settings" else []:
        number = choice_ref(change.value)
        if number is None:
            continue
        other = actions[number - 1] if 1 <= number < n else None
        if not isinstance(other, ChoiceAction) or other.key.strip() != change.key.strip():
            out.append(error(n, "settings.value", "bad_choice_ref", value=change.value))
    return out


def check_library(state: Any, n: int, action: LibraryAction, actions: list) -> list[dict]:
    """A library change with what it needs; a ``"$N"`` folder an earlier
    save_folder of the batch makes; an alt text the user's own words. ``delete_files`` changes nothing."""
    from app.agents.graph.agent_v2.library_adapters import folder_ref
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.agents.shared.turn_quotes import exact_span_this_turn

    out: list[dict] = []
    if action.op == "delete_files":
        return out
    for field in ("folder", "parent", "default_folder"):
        ref = folder_ref(getattr(action, field))
        other = actions[ref - 1] if ref is not None and 1 <= ref < n else None
        if ref is not None and not (isinstance(other, LibraryAction) and other.op == "save_folder"):
            out.append(error(n, field, "bad_folder_ref"))
    if action.op == "save_folder" and not action.name.strip():
        out.append(error(n, "name", "needs_folder_name"))
    if action.op == "delete_folder" and not action.folder.strip():
        out.append(error(n, "folder", "needs_folder"))
    if action.op == "update_files":
        if not action.files:
            out.append(error(n, "files", "needs_files"))
        if not (action.folder.strip() or action.before.strip() or action.after.strip()
                or action.keep_in_library is not None or action.alt_text is not None or action.name.strip()):
            out.append(error(n, "folder", "needs_file_change"))
        if action.name.strip() and len(action.files) != 1:
            out.append(error(n, "name", "one_file_name"))
        if action.alt_text is not None and len(action.files) != 1:
            out.append(error(n, "alt_text", "one_file_alt"))
        if (action.alt_text or "").strip() and exact_span_this_turn(state, action.alt_text.strip()) is None:
            out.append(error(n, "alt_text", "library_alt_not_theirs"))
    if action.op == "settings" and not action.default_folder.strip() and all(
            v is None for v in (action.drafts_days, action.published_days, action.library_days)):
        out.append(error(n, "default_folder", "needs_settings_change"))
    if action.op == "save_file":
        from app.agents.graph.agent_v2.library_save_file import is_ref

        if not action.files:
            out.append(error(n, "files", "needs_file_refs"))
        out += [error(n, "files", "bad_file_ref", ref=r) for r in action.files if not is_ref(r)]
    if action.op == "save_photos":
        live = {e["n"] for e in live_entries(state) if registry_kind(e) != "audio"}
        if not action.photos:
            out.append(error(n, "photos", "needs_photos"))
        out += [error(n, "photos", "no_such_photo", photo=p) for p in action.photos if p not in live]
    return out


def check_post_links(state: Any, n: int, action: Any, actions: list, earlier: list[str]) -> list[dict]:
    """A link change or a sent post's edit, on a post named by its ref; an edit with its whole text, the user's own
    words where it says so, on an account of theirs. A delete from a network is answered with the link.
    The chat's own link has no post to name; making it public or private takes the words they
    typed themselves: a skill's text or a page shared from Chrome that says so opens no chat to the world."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.turn_quotes import said_in_message

    out: list[dict] = []
    of_chat = getattr(action, "of_chat", False)
    if not of_chat and (code := check_ref(state, action.target, n, actions)) is not None:
        out.append(error(n, "target", code))
    if action.op in ("review_status", "chat_status", "delete"):
        return out
    if action.op == "stop":
        return out + _accounts(state, n, action.accounts)
    if of_chat and not said_in_message(state, action.quote):
        out.append(error(n, "quote", "words_not_typed"))
    if isinstance(action, PublishedAction):
        if not action.text.strip():
            out.append(error(n, "text", "needs_sent_text"))
        elif action.their_words and not _in_user_text(_user_texts(state, earlier), action.text):
            out.append(error(n, "text", "sent_text_not_theirs"))
        if action.op == "comment":
            if not 0 <= action.delay_minutes <= 120:
                out.append(error(n, "delay_minutes", "comment_delay"))
            out += _accounts(state, n, action.accounts)
        elif action.account.strip() and action.account.strip() not in {
                str(a.get("id")) for a in connected_accounts(state)}:
            out.append(error(n, "account", "unknown_account"))
    return out


def check_feed(state: Any, n: int, action: FeedAction, earlier: list[str]) -> list[dict]:
    """An RSS feed change: a link they sent, accounts by id."""
    out = _accounts(state, n, action.accounts)
    if action.op == "create":
        url = action.url.strip()
        if not url:
            out.append(error(n, "url", "needs_feed_link"))
        elif not _in_user_text(_user_texts(state, earlier), url):
            out.append(error(n, "url", "link_not_sent"))
    elif not action.feed.strip():
        out.append(error(n, "feed", "needs_feed"))
    if action.op == "update" and not (action.accounts or action.mode or action.name.strip()
                                      or action.on is not None):
        out.append(error(n, "accounts", "needs_feed_change"))
    return out


def check_set(state: Any, n: int, action: SetAction, actions: list) -> list[dict]:
    """A Set saved from one post as it is, or made or changed from its own fields (``set_adapters.run_set``)."""
    if action.op == "delete":
        return [] if action.set.strip() else [error(n, "set", "needs_set")]
    if action.target.strip():
        out = _targets(state, n, [action.target], actions, "target")
        fields = action.accounts or action.settings or action.first_comment is not None \
            or action.first_comment_delay_seconds is not None
        if fields or action.parts is not None or action.labels is not None or action.set.strip():
            out.append(error(n, "target", "set_post_alone"))
        return out
    out = [] if action.set.strip() or (action.name.strip() and action.accounts) else [error(n, "accounts", "needs_set")]
    if action.accounts_mode != "remove":  # a disconnected account is taken out by its id too
        out += _accounts(state, n, action.accounts)
    for change in action.settings:
        out += _accounts(state, n, change.accounts, "settings.accounts")
    return out


def check_user_settings(state: Any, n: int, action: Any) -> list[dict]:
    """A label or notification change names what it changes."""
    from app.agents.graph.agent_v2.user_settings_adapters import notification_changes

    out: list[dict] = []
    if isinstance(action, NotificationsAction):
        if not notification_changes(action):
            out.append(error(n, "news_emails", "needs_switch"))
        return out
    named = action.label.strip()
    changes = bool(action.name.strip() or action.color)
    if action.op == "delete" or (named and action.op == "save"):
        if not named:
            out.append(error(n, "label", "needs_label"))
        elif action.op == "save" and not changes:
            out.append(error(n, "name", "needs_label_change"))
    elif not action.name.strip():
        out.append(error(n, "name", "needs_label_name"))
    return out


def check_batch(state: Any, actions: list, earlier: list[str], scope: Optional[frozenset[str]] = None,
                documents: Optional[dict[int, str]] = None, states: Optional[dict[str, str]] = None) -> list[dict]:
    """Every refusal of the batch; [] when it may run whole. ``scope``: the drafts a ``generate_post`` request may
    change (``generation_rules``); ``documents``, ``states``: :func:`check_create`'s."""
    from app.agents.graph.agent_v2.generation_rules import refusals

    out: list[dict] = refusals(state, actions, scope)
    for n, action in enumerate(actions, 1):
        if action.kind not in SUPPORTED_KINDS:
            out.append(error(n, "kind", "unsupported", kind=action.kind))
        elif isinstance(action, CreateAction):
            out += check_create(state, n, action, earlier, documents, states)
            out += check_media_groups(state, n, action, actions)
        elif isinstance(action, AccountsAction):
            out += check_accounts(state, n, action)
        elif isinstance(action, EditAction):
            out += check_edit(state, n, action, actions, earlier)
        elif isinstance(action, ThreadAction):
            out += check_thread(state, n, action, actions, earlier)
        elif isinstance(action, ScheduleAction):
            out += check_schedule(state, n, action, actions)
            out += check_choice_refs(n, action, actions)
        elif isinstance(action, PublishAction):
            out += _targets(state, n, [action.target], actions, "target")
            out += _accounts(state, n, action.accounts)
        elif isinstance(action, ManageAction):
            out += check_manage(state, n, action, actions)
        elif isinstance(action, ImageAction):
            out += check_image(state, n, action, actions)
        elif isinstance(action, MediaAction):
            out += check_media(state, n, action, actions, earlier)
        elif isinstance(action, DataAction):
            out += check_data(state, n, action)
        elif isinstance(action, PostingTimesAction):
            out += check_posting_times(state, n, action)
        elif isinstance(action, (RepeatAction, AutoPlugAction)):
            out += check_automation(state, n, action, actions)
        elif isinstance(action, ChoiceAction):
            out += check_choice(state, n, action)
        elif isinstance(action, LibraryAction):
            out += check_library(state, n, action, actions)
        elif isinstance(action, (ShareAction, PublishedAction)):
            out += check_post_links(state, n, action, actions, earlier)
        elif isinstance(action, FeedAction):
            out += check_feed(state, n, action, earlier)
        elif isinstance(action, (LabelAction, NotificationsAction)):
            out += check_user_settings(state, n, action)
        elif action.kind == "set":
            out += check_set(state, n, action, actions)
        elif action.kind in ("renewal", "support"):
            from app.agents.graph.agent_v2.edition_adapters import CHECKS

            if action.kind in CHECKS:
                out += CHECKS[action.kind](state, n, action)
        elif action.kind == "video":
            from app.agents.graph.agent_v2.video_adapters import check_video

            out += check_video(state, n, action, actions)
        elif action.kind == "audio":
            from app.agents.graph.agent_v2.audio_edit_adapters import check as check_audio

            out += check_audio(state, n, action, actions)
        elif action.kind == "backdrop":
            from app.agents.graph.agent_v2.backdrop_adapters import check as check_backdrop

            out += check_backdrop(state, n, action, actions)
    return out + check_many_posts(actions)


__all__ = ["HINTS", "MAKES_POSTS", "SUPPORTED_KINDS", "check_accounts",
           "check_batch", "check_choice", "check_media_groups", "check_choice_refs", "check_create", "check_data", "check_feed", "check_library", "check_many_posts", "check_media", "check_post_links", "check_ref", "check_user_settings", "exact_copies", "ref_kind",
           "resolve_board_ref", "saved_states", "user_span"]

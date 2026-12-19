"""The notes channel of a create turn: what it decided for the user, in their words.

Split out of ``dispatch.py`` on the 500-line rule; finalize renders these lines
under the reply.
"""

from typing import Any, Optional

from app.agents.graph.pipeline.fit_facts import FIT_KEY
from app.agents.graph.pipeline.link_reply import LINK_IN_POST_NOTE
from app.agents.graph.pipeline.network_rules import first_comment_note
from app.agents.graph.pipeline.planner import MAX_COUNT
from app.agents.graph.pipeline.schemas import NormalizedPlan, PostPlan

# An edit asked to use the web: no edit path searches, in any mode.
EDIT_WEB_OFF_NOTE = (
    "Web search does not run when a post is edited, so any links or facts added here come "
    "from the AI model's own knowledge — check them before you publish."
)
# A writer found no fact about the one real occurrence it was asked for.
MISSING_FACTS_REASON = "there were no facts to write this post from."
FACTS_ASK = (
    "To write this truthfully I need the facts: what happened, when, and the details that "
    "matter. Send them and I'll write the post."
)
FACTS_ASK_WEB_OFF = (
    "Web search does not run in this chat, so it could not look this up here; a new chat "
    "from the Studio input can."
)
# Under an edit that added nothing: no "links added" claim.
EDIT_WEB_NOTHING = "Web search does not run when a post is edited, so nothing could be looked up here."
EDIT_WEB_UNCHANGED = (
    "Web search does not run when a post is edited, and nothing could be added without it, "
    "so the post is unchanged."
)

# A post saved though it still makes a claim past the facts its user closed it to, for an AI app.
UNSURE_POST_NOTE = "This post may say more than the facts you gave, so check it before you publish."


def _say_video_notes(state: Any) -> str:
    """The line, once a turn."""
    from app.agents.shared.constants import TURN_RECORD_KEY, VIDEO_NOTES_LINE, VIDEO_NOTES_TOLD_KEY

    record = state.get(TURN_RECORD_KEY)
    turn = record.get("task_id") if isinstance(record, dict) else None
    if turn and state.get(VIDEO_NOTES_TOLD_KEY) == turn:
        return ""
    state[VIDEO_NOTES_TOLD_KEY] = turn or True
    return VIDEO_NOTES_LINE


def _holds_video(state: Any) -> bool:
    """The chat's source is a video's notes, by its stored type (an older reader's transcript is not notes)."""
    from app.agents.tools.link_tools.extract import PARSED_META_KEY, YOUTUBE_SOURCE_TYPE

    meta = state.get(PARSED_META_KEY)
    return isinstance(meta, dict) and meta.get("source_type") == YOUTUBE_SOURCE_TYPE


def _video_notes_line(state: Any, plan: PostPlan) -> str:
    """The line for a create written from a video's notes: from the link itself, from a brief by an agent that read
    the video this turn (another page may have taken the source's slot since), or with facts the chat v2 action says
    it takes from the chat's source (``from_source``)."""
    from app.agents.shared.constants import VIDEO_READ_KEY
    from app.agents.tools.handoff import HANDOFF_BRIEF_KEY

    held, read = _holds_video(state), bool(state.get(VIDEO_READ_KEY))
    if plan.sub_mode == "FROM_LINK":
        told = held or (read and plan.from_source)
    elif plan.sub_mode == "CREATE":
        told = (read and bool(state.get(HANDOFF_BRIEF_KEY))) or (plan.from_source and (held or read))
    else:  # the user's own text: only with facts added to it
        told = plan.from_source and (held or read) and plan.sub_mode == "FROM_TEXT" and not plan.keep_wording
    return _say_video_notes(state) if told else ""


def with_video_note(state: Any, summary: Any, from_source: bool) -> Any:
    """An edit's or thread change's ``summary`` with the line when the action says its new words take facts from the
    chat's source, that is a video's notes (the chat's, or one read this turn), and a post was really changed."""
    from app.agents.graph.pipeline.turn_headline import lost_all
    from app.agents.shared.constants import VIDEO_READ_KEY

    if not from_source or not isinstance(summary, dict) or summary.get("error") or not summary.get("updated"):
        return summary
    if not (_holds_video(state) or state.get(VIDEO_READ_KEY)) or lost_all(state):
        return summary
    line = _say_video_notes(state)
    return {**summary, "notes": [line, *(summary.get("notes") or [])]} if line else summary


def _unsure_note(state: Any, new_posts: list[dict]) -> str:
    """Which of the turn's new posts may say more than the user's closed facts (``closed_facts.mark_unsure``)."""
    ids = [p.get("id") for p in new_posts if isinstance(p, dict) and (p.get(FIT_KEY) or {}).get("claims")]
    if not ids:
        return ""
    from app.agents.graph.pipeline.turn_headline import _numbers, board_number, merged_board

    board = merged_board(state)
    numbers = [n for pid in ids if (n := board_number(board, pid))]
    named = _numbers(numbers) if numbers else "this post"
    it = "it" if len(numbers) < 2 else "them"
    return f"{named[:1].upper()}{named[1:]} may say more than the facts you gave, so check {it} before you publish."


def turn_notes(
    state: Any, plan: PostPlan, norm: NormalizedPlan, created: int,
    new_posts: Optional[list[dict]] = None, research_off: bool = False,
) -> list[str]:
    """Everything the turn decided FOR the user, in their words.

    Until now a turn that picked its own topic, archived five hand-edited posts,
    or quietly clamped "write 15" down to 10 all reported the same single word:
    "Created!". Every one of those silent decisions has a session in the corpus
    where the user's next move was to leave.

    No note speaks in the first person past tense ("I replaced…"): translated
    into uk/ru that tense is gendered and came out as «…».
    """
    notes: list[str] = []
    video_line = _video_notes_line(state, plan) if created else ""
    if video_line:
        notes.append(video_line)
    from app.agents.tools.post_limits import platform_cap_note, unknown_x_tier_note

    requested = plan.user_char_limit if plan.user_char_limit is not None else plan.user_char_target
    cap_note = platform_cap_note(state, requested, norm.char_limit, norm.content_platform)
    if cap_note and created:
        notes.append(cap_note)
    x_note = unknown_x_tier_note(state, new_posts or [])
    if x_note:
        notes.append(x_note)
    if norm.thread_refusal_note:
        notes.append(norm.thread_refusal_note)
    if norm.slide_note and created:  # a carousel clamped or written as text
        notes.append(norm.slide_note)
    comment_note = first_comment_note(norm, new_posts or []) if created else ""
    if comment_note:
        notes.append(comment_note)
    if plan.topic_from_profile and created:
        notes.append(
            "No topic was given, so this one comes from your profile and recent posts. "
            "Name a subject to get posts on that instead."
        )
    # The user asked in words to replace their posts: the new ones were added and
    # the offer under this reply lists the earlier ones its button archives (offer_archive).
    # A wipe the planner proposed on its own gets no offer and no note.
    offered = int(state.get("_turn_archive_offered") or 0)
    if offered and created:
        from app.agents.graph.pipeline.archive_offer import offer_text, offered_posts

        new = "the new one" if created == 1 else "the new ones"
        earlier = "earlier post" if offered == 1 else f"{offered} earlier posts"
        posts = offered_posts(state)
        notes.append(f"Kept your {earlier} and added {new} alongside." + (
            f"\n\n{offer_text(state, posts)}" if posts else ""))
    archived = int(state.get("_turn_archived_count") or 0)
    if archived:
        notes.append(
            f"Replaced {archived} earlier post{'s' if archived > 1 else ''} — "
            f"say \"restore\" to bring {'them' if archived > 1 else 'it'} back."
        )
    if norm.original_missing_ids and created:
        from app.agents.graph.pipeline.turn_headline import _numbers, board_number, merged_board

        board = merged_board(state)
        numbers = [n for pid in norm.original_missing_ids if (n := board_number(board, pid))]
        if numbers:
            # "Closer" on posts some of which have no original stored.
            kept = "it stays as it is" if len(numbers) == 1 else "they stay as they are"
            notes.append(f"Your original text isn't stored for {_numbers(numbers)}, so {kept}.")
    unsure_note = _unsure_note(state, new_posts or [])
    if unsure_note:
        notes.append(unsure_note)
    if plan.count_explicit and plan.count > MAX_COUNT:
        notes.append(
            f"You asked for {plan.count}; {MAX_COUNT} is the most in one go, so here are {MAX_COUNT}. "
            "Ask again for the next batch."
        )
    if plan.web_search_query and not state.get("_web_search_result"):
        notes.append(
            "The web research you asked for could not be reached, so these are written "
            "without it."
        )
    elif research_off and created:
        # The user asked for the web in a mode without it (dispatch dropped the ask).
        notes.append(
            "Web search does not run in this chat (a new chat from the Studio input has it), so "
            "it was not used here: any links or facts in these posts come from the AI model's own "
            "knowledge — check them before you publish."
        )
    # English, like every note: finalize localizes the reply into the router's
    # reply language (the pinned uk copy said «…» against the app's «…»).
    # An image asked for ("generate") is drawn by create_draw, which says what came of it.
    if created and plan.media_request == "attach":
        notes.append("Add your own image or video with Add media on the post card.")
    # The chat photos this turn could not read (chat_photos.py), said, never hidden.
    from app.agents.graph.pipeline.photo_notes import photo_turn_notes

    notes.extend(photo_turn_notes(state))
    return notes


# What a soft-accepted post actually failed to satisfy, in the user's terms.
# `run_one_post` keeps a post that ran out of retries on a contract it could not
# meet — a near-identical option or a thread with the wrong number of parts is
# still better than a gap — but the `note` it returned was dropped on the floor
# here, so the turn said "Created!" and the user found the defect themselves.
_SOFT_ACCEPT_NOTES = {
    "part count differs from requested":
        "One of these threads didn't come out with the number of parts you asked for — "
        "say \"split it into N parts\" and I'll fix it.",
    "option overlaps a sibling":
        "Two of these options ended up close to each other. Ask again and I'll push them "
        "further apart.",
    "longer than the default maximum":
        "One post ran past the default length. Give me a character limit and I'll hold to it.",
    "longer than the requested length":
        "One post came out longer than the length you asked for — say \"shorten it\" and I'll trim it.",
    LINK_IN_POST_NOTE:
        "One post kept its link in the post itself instead of a reply under it.",
}


def soft_accept_notes(results: list[dict[str, Any]]) -> list[str]:
    """One line per distinct contract a kept post could not meet."""
    seen = {r.get("note") for r in results if r.get("success") and r.get("note")}
    lines = [_SOFT_ACCEPT_NOTES[n] for n in _SOFT_ACCEPT_NOTES if n in seen]
    # A thread fitted to a per-part cap with more parts, or split: said once each.
    # The user's text shortened against "keep every word": said too.
    # A network version that kept the shared text or was split to fit (versions.py) too.
    for result in results:
        for key in ("fit_note", "words_note", "versions_note", "slides_note"):
            line = result.get(key) if result.get("success") else None
            if line and line not in lines:
                lines.append(line)
    return lines


def shortfall_of(output: Any) -> dict[str, str]:
    """A writer result's ``shortfall`` entry, only when the writer said one."""
    return {"shortfall": output.shortfall} if output.shortfall else {}


def shortfall_notes(results: list[dict[str, Any]]) -> list[str]:
    """What the writers said the source could not supply (WriterOutput.shortfall), once each."""
    seen: list[str] = []
    for result in results:
        line = (result.get("shortfall") or "").strip() if result.get("success") else ""
        if line and line not in seen:
            seen.append(line)
    return seen

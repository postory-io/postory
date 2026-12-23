"""Authoritative state facts supplied when an edit planner wrongly refuses a post."""

from typing import Any, Optional

from app.agents.graph.pipeline.archived_refs import resolve_position
from app.agents.graph.pipeline.edit_first import edit_planner_line
from app.agents.graph.pipeline.network_edit import versions_block
from app.agents.graph.pipeline.photo_notes import photos_block
from app.agents.graph.pipeline.post_library import library_block
from app.agents.graph.pipeline.post_media import post_media_block
from app.agents.graph.pipeline.plan_language import language_quoted
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
from app.agents.graph.reply_language import quoted
from app.agents.graph.summaries import build_posts_summary
from app.agents.shared.constants import TRANSLATE_INTENT, TURN_INTENT_KEY, TURN_TRANSLATE_LANGUAGES_KEY
from app.agents.shared.selection import selected_ids, stored_ids
from app.agents.shared.state_helpers import get_config_list
from app.agents.shared.turn_skills import image_planner_block


def sole_post_note(state: Any) -> str:
    """Name the only active target when the user has not selected a post."""
    if stored_ids(state):
        return ""
    posts = state.get("posts") or []
    if len(posts) != 1 or not posts[0].get("id"):
        return ""
    return f"SOLE POST: {posts[0]['id']} — target it.\n\n"


def edit_planner_payload(state: Any) -> str:
    """The same input for the first edit plan and its one factual retry."""
    sel = state.get("selected_post_id")
    sel_note = (f"SELECTED POST ID: {sel} — the post a message naming no post is about; a message naming "
                "another post is about that one (per CRITICAL rule).\n\n") if sel else "NO SELECTION — an edit that names no post affects all posts; one that names posts, only those.\n\n"
    several = [] if sel else selected_ids(state)
    if len(several) > 1:  # several ticked
        sel_note = (f"SELECTED POST IDS: {', '.join(several)} — the posts a message naming no post is about, "
                    "every one of them; a message naming another post is about that one (per CRITICAL rule).\n\n")
    from app.agents.graph.pipeline.image_language import prompt_language_line
    from app.agents.graph.pipeline.image_offer_card import default_post

    # "Mention what's on the photo" needs what the photo holds (photo_notes).
    photos = photos_block(state)
    return (
        f"Languages config: {get_config_list(state, 'language')}\n\n"
        # A picture's prompt is in its post's language, never the chat's.
        f"{prompt_language_line(state, default_post(state))}"
        f"{sel_note}"
        f"{sole_post_note(state)}"
        f"{build_posts_summary(state, full_text=True)}\n\n"
        f"{versions_block(state)}"
        f"{post_media_block(state)}"
        # The card's Add media → From library: the newest files by number (post_library).
        f"{library_block(state)}"
        f"{photos + chr(10) * 2 if photos else ''}"
        # An image skill's shape (Quote card: 4:5) is the plan's image_aspect.
        f"{image_planner_block(state, text_plan=True)}"
        f"Recent conversation:\n{state.get('_turn_tail', '(no prior conversation)')}\n\n"
        # A new post asked with this change is written after it (edit_first).
        f"{edit_planner_line(state)}"
        f"User message:\n{state.get('_turn_message', '')}"
    )


def false_error_feedback(state: Any, error: str) -> str:
    listed = ", ".join(
        f"[{index}] id={post.get('id')}" for index, post in enumerate(state.get("posts") or [], 1)
    )
    return (
        f"\n\n## Recheck against current posts\nYou returned error {error!r} with no operations. "
        f"The current active posts are: {listed}. "
        "One rewrite operation per listed post is supported, including threads. "
        "An ordinal or number in any language refers to that index. "
        "An explicit ordinal or id names its target; no UI selection is required. "
        "Re-plan from the user's request. This retry only checks whether a referenced post exists. "
        "Keep an error if the request is not a supported text edit, or if the user "
        "refers to an index above the listed count or an id not listed."
    )


def empty_plan_feedback(state: Any) -> str:
    listed = ", ".join(
        f"[{index}] id={post.get('id')}" for index, post in enumerate(state.get("posts") or [], 1)
    )
    return (
        "\n\n## Recheck: your plan was empty\nYou returned no operations and no error, "
        f"but these posts are on the board: {listed}. "
        "Re-plan from the user's request: emit the operation(s) it asks for, even when a post "
        "already seems to meet it (code checks the result and tells the user). "
        "If it is not a text edit, or names a post that is not listed, set error and error_code."
    )


def referenced_post_id(state: Any, plan: EditPlan) -> tuple[Optional[str], bool]:
    """The post the user named by its place (``plan.referenced_position``), in code.

    Returns (id, False) for a position on the board, (None, True) for one past its
    end, and (None, False) when the user named no single position.
    """
    if plan.referenced_position is None:
        return None, False
    posts = state.get("posts") or []
    index = resolve_position(plan.referenced_position, len(posts))
    if index is None:
        return None, True
    return posts[index].get("id"), False


#: How much of a post the "which one?" list shows: its first words, up to this many characters.
CHOICE_CHARS = 60


def board_choices(state: Any) -> str:
    """The board's posts as the user picks from them, one line each — "1. “Quick tip: …”" — from
    the first part of each post ("no post 9, this chat has 3" listed none); ""
    with no post."""
    lines = []
    for number, post in enumerate(state.get("posts") or [], 1):
        parts = post.get("parts") or []
        text = " ".join(str((parts[0] if parts else None) or post.get("post") or "").split())
        if len(text) > CHOICE_CHARS:
            text = text[:CHOICE_CHARS].rsplit(" ", 1)[0].rstrip(",.;:—-") + "…"
        lines.append(f"{number}. {quoted(text)}" if text else f"{number}.")
    return "\n".join(lines) if any(line.endswith("”") for line in lines) else ""


def position_not_found(state: Any, plan: EditPlan) -> Optional[str]:
    """The answer for a position past the board's end, from code, with the posts to pick from;
    None when in range."""
    _, out_of_range = referenced_post_id(state, plan)
    if not out_of_range:
        return None
    total = len(state.get("posts") or [])
    # No range to name at 0 posts: "(1–0)" read as a bug; at one, "(1–1)".
    if total == 1:
        return f"There's no post {plan.referenced_position} — there's only post 1."
    answer = f"There's no post {plan.referenced_position} — this chat has {total} posts."
    if not total:
        return answer
    choices = board_choices(state)
    return f"{answer} Which one did you mean?\n{choices}" if choices else f"{answer} Which one did you mean (1–{total})?"


def should_retry_false_post_error(state: Any, plan: EditPlan) -> bool:
    """Retry only a false target refusal for a text edit, or the all-post rewrite.

    The planner says why it refused (``error_code``); a refusal for an image,
    media or schedule ask (``not_text_edit``) or a position past the end is
    never re-planned.
    """
    if plan.error_code in ("not_text_edit", "calendar_ask", "out_of_range"):
        return False
    referenced_id, out_of_range = referenced_post_id(state, plan)
    if out_of_range:
        return False
    return bool(
        plan.error_code == "post_not_found"
        or (referenced_id and plan.error_code == "needs_selection")
        or all_posts_language_operations(state, plan)
    )


def all_posts_language_operations(state: Any, plan: EditPlan) -> Optional[list[EditOperation]]:
    """Recover only a requested in-place language rewrite of every original.

    The planner reads the request: ``scope="all"`` (every existing post, now) and
    an ``output_language`` it quoted from this turn. A translation copy leaves
    output_language null by its description, and a wish for future posts is not
    scope "all".
    """
    language = plan.output_language
    if (
        selected_ids(state) or not language or plan.scope != "all"
        or not language_quoted(state, language, plan.output_language_quote)
    ):
        return None
    originals = [post for post in state.get("posts") or []
                 if post.get("id") and not post.get("translated_from")]
    if not originals:
        return None
    return [EditOperation(
        post_id=post["id"], op="rewrite",
        instruction=f"Rewrite this entire post in {language}; keep its meaning and all thread parts.",
    ) for post in originals]


def translate_click(state: Any) -> bool:
    """This turn is the Translate quick action with no single post selected: code makes its copies and says which."""
    return bool(state.get(TURN_INTENT_KEY) == TRANSLATE_INTENT and not state.get("selected_post_id")
                and state.get(TURN_TRANSLATE_LANGUAGES_KEY))


def _quick_translation_operations(state: Any) -> Optional[list[EditOperation]]:
    """Cover each original for the Translate quick action with no single post selected: every original, or
    with several ticked those alone.

    Read from the turn's button intent, its languages and the selection, never the
    message's words.
    """
    if not translate_click(state):
        return None
    chosen = set(selected_ids(state))
    languages = list(state.get(TURN_TRANSLATE_LANGUAGES_KEY))
    posts = list(state.get("posts") or [])
    existing = {
        (post.get("translated_from"), (post.get("translation_language") or "").casefold())
        for post in posts if post.get("translated_from")
    }
    operations = []
    for post in posts:
        if post.get("translated_from") or (chosen and str(post.get("id")) not in chosen):
            continue
        for language in languages:
            if (post.get("id"), language.casefold()) not in existing:
                operations.append(EditOperation(
                    post_id=post["id"], op="translate", target_language=language,
                    instruction=f"Translate this post into {language}.",
                ))
    return operations

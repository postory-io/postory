"""Stable closing copy for interrupted turns; no model calls."""

from app.services import ai_down

RESCUE_CANCELLED = "cancelled"
RESCUE_TIMEOUT = "timeout"
RESCUE_FAILED = "failed"

_RESCUE_HEADLINE = {
    RESCUE_CANCELLED: "Stopped.",
    RESCUE_TIMEOUT: "This took too long and was stopped.",
    RESCUE_FAILED: "Something went wrong and I stopped early.",
}
_RESCUE_RETRY_HINT = {
    # The user pressed stop, so telling them to try again is noise.
    RESCUE_CANCELLED: "",
    RESCUE_TIMEOUT: "Try again — a shorter request or fewer posts is less likely to time out.",
    RESCUE_FAILED: "Please try again.",
}

_RESCUE_HEADLINE_UK = {
    RESCUE_CANCELLED: "Генерацію зупинено.",
    RESCUE_TIMEOUT: "Генерація тривала надто довго й була зупинена.",
    RESCUE_FAILED: "Сталася помилка, тому генерація завершилася завчасно.",
}
_RESCUE_RETRY_HINT_UK = {
    RESCUE_CANCELLED: "",
    RESCUE_TIMEOUT: "Спробуйте ще раз із коротшим запитом або меншою кількістю дописів.",
    RESCUE_FAILED: "Спробуйте ще раз.",
}


# A failed run whose cause the user can act on (`AgentError.code`, set by
# `agent_error.AgentError.from_exception`) closes with that cause instead of the
# generic RESCUE_FAILED line — one message, never a second error bubble beside it,
# and never the internal provider detail. (headline, hint).
_FAILURE_LINES = {
    "service_unavailable": ai_down.CHAT,
    "rate_limited": ("Too many requests right now.", "Please wait a moment and try again."),
    "context_too_long": ("This conversation is too long for the AI to process.", "Please start a new chat."),
    "content_blocked": ("Your message was blocked by the AI safety filter.", "Please rephrase it and try again."),
    "model_unavailable": ("The AI model is temporarily unavailable.", "Please try again in a moment."),
}
_FAILURE_LINES_UK = {
    "service_unavailable": ai_down.CHAT_UK,
    "rate_limited": ("Забагато запитів просто зараз.", "Зачекайте хвилинку й спробуйте ще раз."),
    "context_too_long": ("Ця розмова задовга, щоб ШІ її обробив.", "Почніть новий чат."),
    "content_blocked": ("Ваше повідомлення заблокував безпековий фільтр ШІ.", "Перефразуйте його й спробуйте ще раз."),
    "model_unavailable": ("Модель ШІ тимчасово недоступна.", "Спробуйте ще раз за хвилину."),
}


def _uk_plural(count: int, one: str, few: str, many: str) -> str:
    if count % 100 in (11, 12, 13, 14):
        return many
    return one if count % 10 == 1 else few if count % 10 in (2, 3, 4) else many


def format_rescue_message(
    reason: str, counts: dict[str, int], language: str = "en", failure: str | None = None,
    image_line: str | None = None, action_line: str | None = None, failure_line: str | None = None,
) -> str:
    """The terminal line the user sees when a turn ends without finishing.

    ``failure_line``: a failed run's own headline, with no retry hint (a local subscription's
    refusal says what to do itself: ``local_ai.error_line``).

    Always names what survived: "the transcript just stops" is the single worst
    part of R1 — users sat for minutes waiting for output that had already been
    generated and thrown away. An image turn says what came of its image instead
    (``image_line``, ``graph/pipeline/image_run.reply_line``); a calendar action the turn
    committed leads with what it did (``action_line``, ``agent_rescue_actions``).
    """
    if failure_line and reason == RESCUE_FAILED:
        language = "en"  # the refusal's line is English: what survived is said beside it in the same language
    if image_line:
        lines = _failure_lines(language, failure, failure_line)
        headline = (lines[0] if lines and reason == RESCUE_FAILED else
                    (_RESCUE_HEADLINE_UK if language == "uk" else _RESCUE_HEADLINE).get(reason, ""))
        return f"{headline} {image_line}".strip()
    from app.services.chat_attachments.registry import numbers_label

    kept = counts.get("posts_kept", 0)
    applied = counts.get("updates_applied", 0)
    archived = counts.get("posts_archived", 0)
    edited, saved = list(counts.get("posts_edited") or []), list(counts.get("drafts_saved") or [])
    done = kept or applied or edited or saved

    lines = _failure_lines(language, failure, failure_line)
    if reason != RESCUE_FAILED:
        lines = None

    if language == "uk":
        parts = [lines[0] if lines else _RESCUE_HEADLINE_UK.get(reason, _RESCUE_HEADLINE_UK[RESCUE_FAILED])]
        if kept:
            parts.append(f"{kept} {_uk_plural(kept, 'готовий допис', 'готові дописи', 'готових дописів')} збережено на дошці.")
        if saved:
            parts.append(f"{'Допис' if len(saved) == 1 else 'Дописи'} {numbers_label(saved)} збережено в чернетках.")
        if edited:
            parts.append(f"Правку {'допису' if len(edited) == 1 else 'дописів'} {numbers_label(edited)} збережено.")
        elif applied:
            parts.append(f"{applied} вже {_uk_plural(applied, 'застосовану правку', 'застосовані правки', 'застосованих правок')} збережено.")
        if archived:
            parts.append(f"{archived} {_uk_plural(archived, 'попередній допис', 'попередні дописи', 'попередніх дописів')} вже в архіві; їх можна відновити.")
        if action_line:
            parts[0] = action_line
        elif not done:
            parts.append("Нічого ще не було створено, тому нічого не збережено.")
        hint = lines[1] if lines else _RESCUE_RETRY_HINT_UK.get(reason, "")
        if hint and not action_line:
            parts.append(hint)
        return " ".join(parts)

    parts = [lines[0] if lines else _RESCUE_HEADLINE.get(reason, _RESCUE_HEADLINE[RESCUE_FAILED])]
    if kept:
        noun = "post" if kept == 1 else "posts"
        parts.append(
            f"The {kept} {noun} that {'was' if kept == 1 else 'were'} already finished "
            f"{'has' if kept == 1 else 'have'} been kept — you'll find "
            f"{'it' if kept == 1 else 'them'} on your board."
        )
    if saved:
        parts.append(f"{'Post' if len(saved) == 1 else 'Posts'} {numbers_label(saved)} "
                     f"{'is' if len(saved) == 1 else 'are'} saved to your drafts.")
    if edited:
        one = len(edited) == 1
        parts.append(f"Your {'edit to post' if one else 'edits to posts'} {numbers_label(edited)} "
                     f"{'is' if one else 'are'} saved.")
    elif applied:
        noun = "edit" if applied == 1 else "edits"
        parts.append(f"{applied} already-applied {noun} {'was' if applied == 1 else 'were'} kept too.")
    if archived:
        noun = "post" if archived == 1 else "posts"
        parts.append(
            f"{archived} earlier {noun} had already been moved to the archive; "
            f"you can restore {'it' if archived == 1 else 'them'} from there."
        )
    if action_line:
        parts[0] = action_line
    elif not done:
        parts.append("Nothing had been generated yet, so nothing was saved.")

    hint = lines[1] if lines else _RESCUE_RETRY_HINT.get(reason, "")
    if hint and not action_line:
        parts.append(hint)
    return " ".join(parts)


def _failure_lines(language: str, failure: str | None, failure_line: str | None) -> tuple[str, str] | None:
    """A failed run's (headline, hint): its own line as is, else ``_FAILURE_LINES``' for its code."""
    if failure_line:
        return (failure_line, "")
    if failure == "service_unavailable":
        return ai_down.chat(language)
    return (_FAILURE_LINES_UK if language == "uk" else _FAILURE_LINES).get(failure or "")



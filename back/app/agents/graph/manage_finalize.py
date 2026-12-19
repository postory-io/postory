"""The manage branch's deterministic reply: archive offers, restore, save, list.

Split out of ``finalize.py`` (500-line cap); ``finalize`` re-exports
``manage_finalize_node`` and the helpers its importers use. Code composes the reply;
a fast model rewrites it as a person would say it in this chat, its facts the draft
and the summary alone (``schedule_reply``). When it cannot (an error, an
unusable answer), code's text goes out, ``localize_reply`` translating it with fixed
texts and post bodies carried through as verbatim placeholders.
"""

import logging
import re
from typing import Any

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.archive_offer import forever_line, offer_text, offered_posts
from app.agents.graph.pipeline.archived_refs import ARCHIVE_REPLY_KEY
from app.agents.graph.pipeline.image_first import with_image_text
from app.agents.graph.pipeline.manage_after_edit import completed_edit
from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.graph.reply_language import is_ukrainian, localize_reply
from app.agents.graph.schedule_finalize import log_cards
from app.agents.graph.schedule_reply import written_reply
from app.agents.shared.constants import SETTINGS_CHANGES_KEY, SETTINGS_TURNS_KEY

logger = logging.getLogger(__name__)


def _coerce_summary(node_input: Any) -> dict[str, Any]:
    if isinstance(node_input, dict):
        return node_input
    return {}


_MANAGE_WORDS = {
    "save_to_drafts": "Saved to drafts!",
    "restore_last": "Restored!",
}

# The manage replies a Ukrainian user sees, word for word. Translated on every
# turn they drifted — "…" one turn, "…" the next —
# and said "…" where the app says "…".
_UK_MANAGE = {
    "Saved to drafts!": "Збережено в чернетки!",
    "Restored!": "Відновлено!",
    "Done!": "Готово!",
    "Archived posts:": "Архівні пости:",
    "No archived posts yet.": "Архівних постів поки немає.",
}

def _rule_lines(text: Any) -> list[str]:
    return [line.strip() for line in str(text or "").splitlines() if line.strip()]


#: An account page field's line: (set by the user, given back to what Postory reads).
_PAGE_LINES = {
    "bio": ("Saved the bio for {account}.", "The bio for {account} is back to the one Postory reads."),
    "writing_profile": ("Saved the writing profile for {account}.",
                        "The writing profile for {account} is back to the one Postory builds from your posts."),
    "posting_language": ("Posts for {account} are written in {language} now.",
                         "The posting language for {account} is read from your posts again."),
}


def _settings_text(settings: dict[str, Any], verbatim: dict[str, str]) -> str:
    """One line per setting this turn changed (its card under the reply shows the text and
    Undo), then what could not change and the questions (``manage_settings``). The
    user's names stay verbatim slots."""
    lines: list[str] = []

    def slot(value: Any) -> str:
        key = f"[[SET{len(verbatim) + 1}]]"
        verbatim[key] = str(value or "")
        return key

    def renamed(sigil: str, before: dict, after: dict) -> str:
        new = str(after.get("slug") or "")
        return f" Type {slot(sigil + new)} to use it." if new != before.get("slug") else ""

    def skill_updated(name: str, before: dict, after: dict) -> str:
        """What changed in a skill: its cover alone is said as that (a card from before has none)."""
        cover = after.get("cover_asset_id")
        moved = "cover_asset_id" in before and before["cover_asset_id"] != cover
        rest = any(before.get(k) != after.get(k) for k in ("slug", "name", "description", "instructions"))
        if moved and not rest:
            return f"The skill {name} has a new cover." if cover else f"Removed the cover of the skill {name}."
        also = (" Its cover is new too." if cover else " Its cover is removed too.") if moved else ""
        return f"Updated the skill {name}." + also + renamed("/", before, after)

    for card in settings.get("cards") or []:
        setting = card.get("setting") or {}
        what = setting.get("what")
        if what == "skill":
            before, after = setting.get("skill_before"), setting.get("skill_after")
            name = slot((after or before or {}).get("name"))
            if after and not before:
                lines.append(f"Saved the skill {name}. Type {slot('/' + str(after.get('slug') or ''))} to use it.")
            elif after:
                lines.append(skill_updated(name, before, after))
            else:
                lines.append(f"Deleted the skill {name}.")
        elif what == "element":
            before, after = setting.get("element_before"), setting.get("element_after")
            name = slot((after or before or {}).get("name"))
            if after and not before:
                lines.append(f"Saved {name} to your elements. Type {slot('@' + str(after.get('slug') or ''))} to use it.")
            elif after:
                lines.append(f"Updated {name} in your elements." + renamed("@", before, after))
            else:
                lines.append(f"Deleted {name} from your elements.")
        elif what == "voice":
            state = "on" if setting.get("after_on") else "off"
            lines.append(f"Writing in your style on {slot(setting.get('account'))} is {state} now.")
        elif what == "posting_times":
            from app.services.settings_changes import posting_times_line

            lines.append(posting_times_line(setting, slot(setting.get("account"))))
        elif what == "media":
            from app.services.media_setting_changes import media_line

            lines.append(media_line(setting, slot))
        elif what == "instructions" and setting.get("section") in _PAGE_LINES:
            given, back = _PAGE_LINES[setting["section"]]
            after = str(setting.get("after_text") or "").strip()
            mine = setting["section"] != "posting_language" or (setting.get("after_fields") or {}).get(
                "posting_language_source") == "user"
            if after and mine:
                lines.append(given.format(account=slot(setting.get("account")), language=after))
            else:
                lines.append(back.format(account=slot(setting.get("account"))))
        elif what == "instructions":
            where = {"writer": "your AI instructions for posts", "assistant": "your Assistant Instructions"}.get(
                setting.get("section") or "") or f"the AI instructions for {slot(setting.get('account'))}"
            before, after = _rule_lines(setting.get("before_text")), _rule_lines(setting.get("after_text"))
            if not after:
                lines.append(f"Cleared {where}.")
            elif len(after) < len(before) and set(after) <= set(before):  # lines only taken out
                lines.append(f"Removed it from {where}.")
            else:
                lines.append(f"Saved to {where}.")
    lines += [str(text) for text in [*(settings.get("failures") or []), *(settings.get("asks") or [])] if text]
    return "\n\n".join(lines)


# Preview length of an archived post in the listing.
_LISTING_PREVIEW_CHARS = 120


def _preview(body: str, limit: int = _LISTING_PREVIEW_CHARS) -> str:
    """One line of ``body``, cut at a word boundary with "…" when it is longer."""
    text = " ".join(body.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:.-–—") + "…"


def _uk_archived_noun(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "архівний пост"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "архівні пости"
    return "архівних постів"


def _uk_noun(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "пост"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "пости"
    return "постів"


def _board_not_found_message(found: dict[str, Any], uk: bool) -> str:
    """"Which one?" for a board position past the end ("the fifth" of 1 post)."""
    total = int(found.get("total") or 0)
    # The answer follows what the user asked to do: a save was told about deleting.
    save = found.get("action") == "save_to_drafts"
    which = bool(found.get("which"))
    if not total:
        if save:
            if uk:
                return "Ще немає поста, який можна зберегти. Спершу напишіть пост — тоді збережу його в чернетки."
            return "There's no post to save yet. Write one first, then I'll save it to drafts."
        if which:
            # "delete it" in an empty chat named no number: no "with that number".
            if uk:
                return "Немає чого видаляти — у чаті ще немає постів."
            return "There's nothing to delete — this chat has no posts yet."
        # No number to name at 0 posts: "(1–0)" read as a bug.
        if uk:
            return "Такого поста немає — у чаті ще немає постів."
        return "There's no post with that number — this chat has no posts yet."
    span = "1" if total == 1 else f"1–{total}"
    if found.get("missing"):
        # A post named by content ("the one about tea") matched none: no "with that number".
        if uk:
            return f"Такого поста не знайдено — назвіть його номер ({span})."
        return f"I couldn't find that post — tell me its number ({span})."
    if which:
        # No post named, several on the board (save, delete): ask, act on nothing.
        if uk:
            return f"Який пост {'зберегти' if save else 'видалити'}? Назвіть його номер ({span})."
        return f"Which post should I {'save' if save else 'delete'}? Tell me its number ({span})."
    if uk:
        example = f"збережи номер {total} в чернетки" if save else f"видали номер {total}"
        return (
            f"Такого поста немає — у вас {total} {_uk_noun(total)} у чаті. "
            f"Назвіть його номер ({span}), наприклад: «{example}»."
        )
    noun = "post" if total == 1 else "posts"
    example = f"save number {total} to drafts" if save else f"delete number {total}"
    return (
        f"There's no post with that number — you have {total} {noun} in this chat. "
        f"Tell me its number ({span}), e.g. \"{example}\"."
    )


def _archived_not_found_message(found: dict[str, Any], uk: bool) -> str:
    """"Which one?" for an archived ordinal that names no archived post.

    Built from the archive's real count, never the planner's free text ("The
    referenced post does not exist.") — that told the user nothing to do next.
    The example names a number that exists, so repeating it works.
    """
    total = int(found.get("total") or 0)
    listed = int(found.get("listed") or 0)
    if not total:
        if uk:
            return "В архіві немає постів — тут нічого видаляти."
        return "You have no archived posts — there's nothing there to delete."
    span = "1" if listed == 1 else f"1–{listed}"
    if found.get("which"):
        # A delete that named no archived number: ask which, never "isn't in your archive".
        if uk:
            return f"Який архівний пост видалити? Назвіть його номер ({span})."
        return f"Which archived post should I delete? Tell me its number ({span})."
    if uk:
        return (
            f"Такого поста в архіві немає — у вас {total} {_uk_archived_noun(total)}. "
            f"Назвіть його номер в архівному списку ({span}), наприклад: «видали номер {listed}»."
        )
    noun = "archived post" if total == 1 else "archived posts"
    return (
        f"That post isn't in your archive — you have {total} {noun}. "
        f"Tell me its number in the archived list ({span}), e.g. \"delete number {listed}\"."
    )


def _restore_not_found_message(uk: bool) -> str:
    """A restore with nothing archived: about restoring, never "nothing to delete"."""
    if uk:
        return "В архіві немає постів, які можна відновити."
    return "There are no archived posts to restore."


def _board_list(state: Any) -> str:
    """"1. How we ship…" — each board post by its number and start, so a "which one?" can be
    answered ("tell me its number" listed none)."""
    from app.agents.graph.pipeline.archive_offer import _preview

    posts = [p if isinstance(p, dict) else {} for p in state.get("posts") or []]
    return "\n".join(
        f"{n}. {_escape_block_marker(_preview((post.get('parts') or [None])[0] or post.get('post')) or '(no text)')}"
        for n, post in enumerate(posts, 1))


# Where the archived-post bodies go: the user's own text is never translated.
_POSTS_SLOT = "[[POSTS]]"
# Where the board's posts go under a "which one?" (their own words inside).
_BOARD_SLOT = "[[BOARD]]"
# Where the archive offer goes (its posts' own words inside): carried verbatim.
_OFFER_SLOT = "[[ARCHIVE_OFFER]]"
#: The handles code's "which account?" lists, kept whole through the reply's rewrite.
_ACCOUNTS_SLOT = "[[ACCOUNTS]]"


# A markdown block marker at the start of a body ("- tip", "1. step", "# Title",
# "> quote", "---") turns the listing line "3. - tip" into a nested bullet,
# heading or rule inside the numbered list. Group 1 is the digits of an ordered
# marker: its backslash goes before the "." / ")", every other one at the start.
_BLOCK_MARKER_RE = re.compile(
    r"^(?:(\d{1,9})[.)](?=\s|$)|[-*+](?=\s|$)|#{1,6}(?=\s|$)|>|([-*_])(?:\s*\2){2,}\s*$)"
)


def _escape_block_marker(body: str) -> str:
    """The body with a leading markdown block marker backslash-escaped, else as is."""
    m = _BLOCK_MARKER_RE.match(body)
    if not m:
        return body
    at = len(m.group(1)) if m.group(1) else 0
    return f"{body[:at]}\\{body[at:]}"


#: Code's own lines a model-written reply phrases (pinned uk templates, else slots only here).
_PHRASED = ("[[NOT_FOUND]]", "[[RESTORE]]", "[[DONE]]", "[[HEADING]]")


def _facts(summary: dict[str, Any], settings: Any) -> dict[str, Any]:
    """The summary's plain fields for the model (post bodies counted, never sent twice)."""
    facts = {k: v for k, v in summary.items() if isinstance(v, (str, int, float, bool, list)) and k != "history"}
    if "history" in summary:
        facts["archived_listed"] = len(summary.get("history") or [])
    if isinstance(settings, dict) and settings.get("cards"):
        facts["settings_changed"] = len(settings["cards"])
    return facts


def compose(state: Any, summary: dict[str, Any], uk: bool, settings: Any) -> tuple[str, dict[str, str], bool]:
    """The reply's text, its verbatim slots, and whether it holds a planner's words."""
    # Text that reaches the user as is: archived bodies (never translated) and,
    # for a Ukrainian reply, the pinned templates. Each sits in the message as a
    # placeholder the translation must carry through untouched.
    verbatim: dict[str, str] = {}
    settings_line = _settings_text(settings, verbatim) if isinstance(settings, dict) else ""

    def fixed(text: str, slot: str) -> str:
        if uk and text in _UK_MANAGE:
            verbatim[slot] = _UK_MANAGE[text]
            return slot
        return text

    # Guard error (unparseable manage request, nothing to act on) → nothing done.
    error = summary.get("error")
    if error:
        return "\n\n".join(t for t in (settings_line, str(error)) if t), verbatim, True  # a planner's words

    done = summary.get("done", 0)
    failed = summary.get("failed", 0)
    failures = summary.get("failures") or []
    kind = summary.get("kind", "")
    not_found = summary.get("archived_not_found")
    board_not_found = summary.get("board_not_found")
    offer_posts = offered_posts(state) if summary.get("archive_offered") else []
    # Both go out verbatim, the model's English draft too: their fixed words in the reply's language.
    reply_uk = uk or is_ukrainian(state)
    if offer_posts:
        verbatim[_OFFER_SLOT] = offer_text(state, offer_posts, uk=reply_uk)
    if summary.get("delete_forever"):
        verbatim["[[FOREVER]]"] = forever_line(uk=reply_uk)
    # Every question the turn asks — code's "which account?" and the planner's "which post?" beside it
    # each its own line; the accounts code lists are a fixed slot the rewrite keeps whole.
    asks = [str(a) for a in summary.get("asks") or [] if a]
    ask = "\n\n".join(a[:1].upper() + a[1:] for a in dict.fromkeys(asks))
    listed = str(summary.get("ask_accounts") or "")
    if listed and listed in ask:
        verbatim[_ACCOUNTS_SLOT] = listed
        ask = ask.replace(listed, _ACCOUNTS_SLOT, 1)

    if kind == "settings":
        # Only settings ran: their lines are the reply.
        message = ""
    elif (offer_posts or summary.get("delete_forever")) and not done and "history" not in summary:
        # Nothing archived: the offer's button under this reply does it; deleting
        # forever is the user's own act in their Archive.
        message = "\n\n".join(slot for slot, on in ((_OFFER_SLOT, offer_posts), ("[[FOREVER]]", summary.get(
            "delete_forever"))) if on)
        if failed:
            message += f"\n\nFailed: {failures[0] if failures else 'something went wrong.'}"
    elif summary.get("restore_not_found") and not done and not failed:
        # Nothing archived to bring back: a fixed answer, never "Failed: …".
        state[ARCHIVE_REPLY_KEY] = True
        verbatim["[[NOT_FOUND]]"] = _restore_not_found_message(uk)
        message = "[[NOT_FOUND]]"
    elif board_not_found is not None and not done:
        # Nothing was actioned; the count is code's, not the planner's. The board's posts
        # follow, so the user can pick one.
        verbatim["[[NOT_FOUND]]"] = _board_not_found_message(board_not_found, uk)
        message = "[[NOT_FOUND]]"
        if board_not_found.get("total") and (listed := _board_list(state)):
            verbatim[_BOARD_SLOT] = listed
            message += f"\n\n{_BOARD_SLOT}"
    elif not_found is not None and not done:
        # Nothing was actioned. The answer is about the archive,
        # so the user's next ordinal points into it (routing reads this).
        state[ARCHIVE_REPLY_KEY] = True
        if not not_found.get("total") and "history" in summary:
            # The empty listing below already says there is nothing there.
            message = ""
        else:
            verbatim["[[NOT_FOUND]]"] = _archived_not_found_message(not_found, uk)
            message = "[[NOT_FOUND]]"
    elif ask and not done and not failed:
        # A question ("you have 2 Bluesky accounts — say which one"), never "Failed:" (i).
        message = ask
    elif failed and not done:
        # Nothing was actioned.
        reason = failures[0] if failures else "something went wrong."
        message = f"Failed: {reason}"
    elif "history" in summary and not done:
        # Pure listing: the archived posts below ARE the answer, no verb needed.
        message = ""
    elif kind == "restore_last" and summary.get("undo_line"):
        # What the undo took back, by the posts' places (manage_undo), never a bare "Restored!"; the
        # posts the last change added are offered by the footer below, once.
        message = str(summary["undo_line"])
        if failed:
            message += f" ({failed} failed)"
    else:
        message = fixed(_MANAGE_WORDS.get(kind, "Done!"), "[[DONE]]")
        if failed:
            message += f" ({failed} failed)"

    # A history listing rides ALONG with whatever else the turn did — it used to
    # short-circuit and swallow the other operations ("show my archived posts and
    # delete the second one" listed, and never deleted).
    if "history" in summary:
        state[ARCHIVE_REPLY_KEY] = True
        archived = summary.get("history") or []
        if archived:
            heading = fixed("Archived posts:", "[[HEADING]]")
            lines = []
            for i, p in enumerate(archived, 1):
                body = _preview(p.get("post", "") or "")
                lines.append(f"{i}. {_escape_block_marker(body)}")
            # Filled last: a post body is never scanned for another placeholder.
            verbatim[_POSTS_SLOT] = "\n".join(lines)
            listing = f"{heading}\n{_POSTS_SLOT}"
        else:
            listing = fixed("No archived posts yet.", "[[HEADING]]")
        # lstrip only: a listing line can legitimately end in a space (an empty
        # post body renders as "3. ") and stripping the whole message eats it.
        message = f"{message}\n\n{listing}".lstrip("\n")

    if summary.get("restore_not_found") and (done or failed):
        # Beside what ran (a save, a listing): the restore still says why it brought nothing back.
        verbatim["[[RESTORE]]"] = _restore_not_found_message(uk)
        message = f"{message}\n\n[[RESTORE]]".lstrip("\n")
    if ask and (done or failed):
        message = f"{message}\n\n{ask}".lstrip("\n")  # asked beside what ran: still a question
    # What the turn declined to do. A wipe the user's own message did not ask for
    # is vetoed in code; saying "Done!" while quietly keeping the other posts is
    # the same silent mismatch the veto exists to prevent.
    note = summary.get("note")
    if note:
        message = f"{message}\n\n{note}".lstrip("\n")
    if done or "history" in summary:
        # Beside what ran (a save, a listing): the offer and the Archive's link still say their part.
        for slot, on in ((_OFFER_SLOT, offer_posts), ("[[FOREVER]]", summary.get("delete_forever"))):
            if on:
                message = f"{message}\n\n{slot}".lstrip("\n")

    if settings_line:
        message = f"{settings_line}\n\n{message}".rstrip("\n")

    # Post bodies are filled last, so none is ever scanned for a fixed slot.
    bodies = (_OFFER_SLOT, _POSTS_SLOT, _BOARD_SLOT)
    verbatim = {
        **{k: v for k, v in verbatim.items() if k not in bodies},
        **{k: verbatim[k] for k in bodies if k in verbatim},
    }
    # A failure may be the planner's own words (``plan.error``): into the reply's language, English too.
    return message, verbatim, bool(failures) or bool(summary.get("planner_ask"))


async def manage_finalize_node(ctx: Context, node_input: Any):
    """Compose the user-facing reply for the manage branch.

    A manage turn is never a generation: it offers an archive, restores, saves or
    lists posts the user already has, and writes none. Every typed manage turn
    ends here, so this is the one place it is marked free (the archive offer's
    click is SCHEDULE's reply, ``archive_offer``).
    """
    state = ctx.state
    mark_noop(state)
    summary = _coerce_summary(node_input)
    uk = is_ukrainian(state)
    # The settings this turn changed: their lines lead the reply, their cards go under it.
    settings = state.get(SETTINGS_CHANGES_KEY) or {}
    state[SETTINGS_CHANGES_KEY] = None
    if isinstance(settings, dict):
        log_cards(state, settings.get("cards") or [])
        invocation = getattr(ctx, "invocation_id", None)
        if settings.get("cards") and invocation:
            # Its words are saved now; later turns read the setting, never the ask (summaries).
            state[SETTINGS_TURNS_KEY] = [*(state.get(SETTINGS_TURNS_KEY) or [])[-49:], invocation]
    message, verbatim, model_written = compose(state, summary, uk, settings)
    logger.info(f"[GRAPH] manage_finalize: {message[:200]}")
    # The model's draft: code's English, its own fixed lines inline, post text and names as slots.
    draft, slots, _ = compose(state, summary, False, settings)
    for key in _PHRASED:
        if key in slots:
            draft = draft.replace(key, slots.pop(key))
    # An image drawn first this turn (image_first) leads the reply, whatever the save did.
    draft, slots = with_image_text(state, draft, slots)
    facts = _facts(summary, settings)
    if completed := completed_edit(state):
        facts["completed_post_edit"] = completed
    reply = await written_reply(state, branch="manage", draft=draft, slots=slots, facts=facts,
                                uk=uk)
    if reply is None:
        message, verbatim = with_image_text(state, message, verbatim)
        reply = await localize_reply(state, message, verbatim, model_written=model_written)
    return Event(message=reply)

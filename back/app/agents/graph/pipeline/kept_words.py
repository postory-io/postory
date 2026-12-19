"""The user's own text kept as written, whatever the per-part cap.

"Turn my text into a 2-part thread and keep every word" on a free X account (280
per part) came back as two 280-character parts holding half the text, under a
bare "Created!". Two parts cannot hold 1,150 characters; the
user's words win over the part count: their text is split across as many parts
as it needs by code (``split_to_fit``, never reworded) and the reply says the
count differs. Whatever is still saved without every source word says so in the reply:
the check compares the source's words with the saved post's, never the writer's own word.

Words ADDED count too: a writer that copied one of the user's sentences to
the top of part 1 as a hook saved it twice. Words are compared as a multiset, each
occurrence counted; only a part number ("1/4", "(2/5)", "3/") is formatting, not
words, and is left out of the added count.

Every shape is checked: "keep my typos as is" on a single post came back with
the typos fixed and only a note saying so. A single post whose text is over a network's
limit (or our default) is saved by code exactly as written, for every account
(``keeps_whole``): X's 280 cut a text LinkedIn had room for. Its publish is
held on the account it is too long for, as a by-hand draft's is, and the reply says so
(``held_text``). Only a length the user set (named this turn, or the chat's Length), a
carousel's caption and one of several posts may still lose words past the cap; a note
then says the text was shortened, and "changed" when words were also put in. In chat v2
a text that fits is saved by code too, unless its layout was asked (``PostPlan.exact_text``):
the writer kept the words but put each sentence on its own line.

The source is the planner's copy of the user's text, and a copy can be wrong:
"5 parts, exactly these, no changes: Part 1: … Part 5: …" came back with a part twice
and the user's "Part N:" labels kept, so the writer's right first draft was sent back
for "missing" words until it copied both. The planner names the user's own part labels
(``PostPlan.part_labels``: a model reads what a label is), each a span of this turn's
message or of an earlier one; the saved parts may keep or leave out their words. A
planner told instead to leave the labels out of its copy dropped a list's own "1." too
(2 of 2 local runs). Code checks only that no word of the copy occurs more often than in
one of the user's own messages (``words_within_a_user_text``): this turn's, the brief or
asked request, or an earlier user message the session retains — "paste text" in one turn
and "now make it a thread, keep every word" in the next is the free-X 280 case was
built for. Each message is compared on its own, so a part the planner repeated, or a
copy pooled from two messages, still fails. A copy that fails is not checked against:
the writer keeps its keep-every-word rules, but no saved post is sent back, split or
noted by it.

A copy that adds nothing may still leave words out: an earlier paste's closing
"Done." dropped by the planner was saved without it under a bare "Created!". So the words
of the user's message from the copy's first word to that message's end that the copy
lacks (``turn_quotes.words_left_out``; their part labels aside, and what follows the text
when it holds their "keep every word") are said in the reply — what precedes the copy is
their instruction ("Here is my text:"), never their text. The copy is still split and
checked: every word of it is theirs.

A copy that is not checked against (a word more often than in any user message) left the
saved post unread: a ~570-word paste that repeats sentences was saved without
its closing "Done." under a bare "Created!". Its saved post is read instead against the
user's own messages by the same span rule (``saved_words_left_out``; the post's extra
words, a part the planner repeated, aside), and a word of theirs it lacks is said in the
reply. Nothing on that path is sent back or split.
"""

import re
from collections import Counter
from typing import Any, Optional, Sequence

from app.agents.graph.pipeline.schemas import NormalizedPlan, PostPlan

#: True while a chat v2 create runs on the user's own text: its copy is their span exactly (``agent_v2.validate
#: .exact_copies``), so what follows the span in their message is their instruction ("… and schedule it for
#: December 5"), never words left out.
THEIR_SPAN_KEY = "_their_text_span"

# Missing or added words listed back to the writer, at most.
_LISTED = 12

# A thread's part number: "1/4", "(2/5)", "[3/5]", "4/" — formatting, not the user's words.
_PART_NUMBER = re.compile(r"[(\[]?\b\d{1,2}\s*/\s*(?:\d{1,2}\b)?[)\]]?")


def asks_to_keep_wording(state: Any, plan: PostPlan) -> bool:
    """The planner's keep_wording, only with the user's own text and their words for it this turn."""
    from app.agents.shared.turn_quotes import quoted_this_turn

    return bool(plan.keep_wording and plan.source_text.strip() and quoted_this_turn(
        state, plan.keep_wording_quote, brief_ok=True, asked_ok=True))


def checks_kept_words(state: Any, plan: PostPlan, earlier: Sequence[str] = ()) -> bool:
    """The saved post is checked against ``plan.source_text`` only when that copy holds
    no word more often than one of the user's own messages: this turn's, the brief or
    asked request, or one of the ``earlier`` user messages of the session."""
    from app.agents.shared.turn_quotes import words_within_a_user_text

    return words_within_a_user_text(
        state, plan.source_text, brief_ok=True, asked_ok=True, earlier=earlier)


def kept_part_labels(state: Any, plan: PostPlan, earlier: Sequence[str] = ()) -> list[str]:
    """The planner's part labels that are spans of one of the user's own messages, the
    ``earlier`` ones of the session too."""
    from app.agents.shared.turn_quotes import quoted_this_turn

    return [label for label in plan.part_labels
            if quoted_this_turn(state, label, brief_ok=True, asked_ok=True, earlier=earlier)]


def kept_words_left_out(state: Any, plan: PostPlan, labels: Sequence[str],
                        earlier: Sequence[str] = ()) -> list[str]:
    """The words of the user's message the planner's copy leaves out — after their text's
    start, their part labels aside (``words_left_out``): a dropped closing
    "Done." is said in the reply, never saved silently under a bare "Created!"."""
    from app.agents.shared.turn_quotes import words_left_out

    if state.get(THEIR_SPAN_KEY):
        return []
    return words_left_out(state, plan.source_text, labels, plan.keep_wording_quote,
                          brief_ok=True, asked_ok=True, earlier=earlier) or []


def saved_words_left_out(state: Any, norm: NormalizedPlan, saved: list[str]) -> list[str]:
    """The words of the user's message a saved post lacks, when the planner's copy was not
    checked against: ``words_left_out`` with the saved parts as the copy — part
    numbers aside, and words the message lacks (a repeated part) not counted."""
    from app.agents.shared.turn_quotes import words_left_out

    text = "\n".join(_PART_NUMBER.sub(" ", part) for part in saved)
    # A number taken out as a part number ("24/7" too) is never named as left out.
    numbers = [n for part in saved for n in _PART_NUMBER.findall(part)]
    if state.get(THEIR_SPAN_KEY):  # their span is the text: only its words count
        return missing_words(norm.plan.source_text, [text], [*norm.keep_wording_labels, *numbers])
    return words_left_out(state, text, [*norm.keep_wording_labels, *numbers], norm.plan.keep_wording_quote,
                          brief_ok=True, asked_ok=True, earlier=norm.keep_wording_earlier,
                          extra_ok=True) or []


def _left_out_note(left_out: list[str]) -> str:
    listed = ", ".join(f'"{word}"' for word in dict.fromkeys(left_out[:_LISTED]))
    return (f"You asked to keep every word, but {len(left_out)} of your words "
            f"{'is' if len(left_out) == 1 else 'are'} not in the post: {listed}.")


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def missing_words(source: str, saved: list[str], labels: Optional[list[str]] = None) -> list[str]:
    """The source's words the saved texts lack (each occurrence counted), in source order;
    the words of the user's own part ``labels`` may be left out."""
    left = (Counter(_words(source)) - Counter(w for text in saved for w in _words(text))
            - Counter(w for label in labels or [] for w in _words(label)))
    missing = []
    for word in _words(source):
        if left[word]:
            left[word] -= 1
            missing.append(word)
    return missing


def added_words(source: str, saved: list[str]) -> list[str]:
    """The saved texts' words the source lacks (each occurrence counted: a repeated
    sentence is added), in saved order; part numbers are not words."""
    saved_words = [w for text in saved for w in _words(_PART_NUMBER.sub(" ", text))]
    left = Counter(saved_words) - Counter(_words(source))
    added = []
    for word in saved_words:
        if left[word]:
            left[word] -= 1
            added.append(word)
    return added


def _hard_thread(norm: NormalizedPlan) -> bool:
    return norm.is_thread and norm.char_limit is not None and not norm.char_limit_is_default


def verbatim_parts(norm: NormalizedPlan, fallback: bool = False) -> Optional[list[str]]:
    """The user's text split to the hard per-part cap where it breaks, when the words
    must win: it needs more parts than the user named, or no count was named and it
    needs 2+. ``fallback``: the writer kept dropping words, so any 2+ split. None when
    the writer should split it (it fits the count), or no split of 2-25 parts exists."""
    from app.agents.graph.pipeline.thread_fit import split_to_fit  # thread_fit imports the planner

    if not (norm.keep_wording_checked and _hard_thread(norm)):
        return None
    parts = split_to_fit([norm.plan.source_text], norm.char_limit, norm.content_platform)
    if not parts or len(parts) < 2:
        return None
    if fallback or norm.thread_parts is None or len(parts) > norm.thread_parts:
        return parts
    return None


def _over_single_cap(norm: NormalizedPlan) -> bool:
    """A single post whose source is longer than its cap: it cannot keep every word."""
    from app.agents.tools.post_limits import counting_platform
    from app.services.post_length import post_length

    cap = norm.char_limit
    return (not norm.is_thread and cap is not None
            and post_length(counting_platform(norm.content_platform), norm.plan.source_text.strip()) > cap)


def keeps_whole(state: Any, norm: NormalizedPlan) -> bool:
    """The user's text is the one single post as written: over its limit (the network's or our default), or in chat
    v2 any kept text they did not ask to lay out (``PostPlan.exact_text``). Never over a length they set — a number
    named this turn, or the chat's Length. Never a carousel's caption, an only-add request or one of several posts
    (each takes its share); nor, where it fits, a combine or a link they ask to add: the writer's."""
    from app.agents.graph.pipeline.lean_length import enforced_limit
    from app.agents.graph.pipeline.link_reply import post_links
    from app.agents.tools.post_limits import counting_platform, target_ceiling
    from app.agents.generation_turn import turn_char_limit
    from app.services.post_length import post_length

    if (not norm.keep_wording_checked or norm.is_thread or norm.total_posts != 1 or norm.slide_mode
            or norm.adds_to_post or norm.revise_source_texts):
        return False
    limit, text = enforced_limit(norm)[0], norm.plan.source_text.strip()
    length = post_length(counting_platform(norm.content_platform), text)
    adds_link = norm.link_request == "include" and not post_links(text)
    exact = norm.plan.exact_text and not norm.combine_source_texts and not adds_link
    target = norm.plan.user_char_target
    own = (norm.plan.user_char_limit, target_ceiling(target) if target else None, turn_char_limit(state))
    return ((exact or (limit is not None and length > limit))
            and not any(n is not None and length > int(n) for n in own))


def _added_to_post_missing(norm: NormalizedPlan, saved: list[str]) -> list[str]:
    """The selected post's words an only-add request left out; additions are its point."""
    return missing_words(norm.recreate_source_text or "", saved) if norm.adds_to_post else []


def changed_words_feedback(norm: NormalizedPlan, saved: list[str]) -> Optional[str]:
    """The writer's rejection when the user's text they asked to keep is not exactly their
    words: some left out or changed, or some added or repeated — any shape, but a single
    post over its cap. A request that only adds to the selected post (any shape) is
    rejected when its words are left out."""
    dropped = _added_to_post_missing(norm, saved)
    if dropped:
        return (
            f"The user asked only to add to their post, and {len(dropped)} of its words are missing "
            f"({', '.join(dict.fromkeys(dropped[:_LISTED]))}). Copy their post word for word, each "
            "sentence in order, and add only what they asked — never shorten, rephrase or drop any "
            "of it (no new hook or opening)."
        )
    if not norm.keep_wording_checked or _over_single_cap(norm):
        return None
    source = norm.plan.source_text
    missing = missing_words(source, saved, norm.keep_wording_labels)
    added = added_words(source, saved)
    if not (missing or added):
        return None
    found = []
    if missing:
        found.append(f"{len(missing)} of its words are missing "
                     f"({', '.join(dict.fromkeys(missing[:_LISTED]))})")
    if added:
        found.append(f"{len(added)} words that are not in their text were added or repeated "
                     f"({', '.join(dict.fromkeys(added[:_LISTED]))})")
    copy = ("Copy their text into the parts word for word, each sentence once and in order — "
            "split it between sentences" if norm.is_thread else
            "Copy their text word for word, each sentence once and in order — only line breaks "
            "between sentences are yours")
    return (
        f"The user asked to keep every word of their text, and {' and '.join(found)}. {copy}; "
        "keep their spelling exactly, typos included, and never fix, shorten, rephrase, repeat "
        "or add to it (no hook, title or hashtag)."
    )


def kept_words_note(state: Any, norm: NormalizedPlan, result: dict[str, Any]) -> dict[str, Any]:
    """``result`` with a ``words_note`` when its saved post is not the user's text they
    asked to keep — words left out or added: said, never a bare "Created!"."""
    if not ((norm.keep_wording or norm.adds_to_post) and result.get("success")):
        return result
    post = state.get(f"_pending_post:{result.get('post_id')}") or {}
    saved = post.get("parts") or [post.get("post") or ""]
    if norm.keep_wording and not (norm.keep_wording_checked or norm.adds_to_post):
        # The copy is not the user's words: the saved post is read against their message.
        left_out = saved_words_left_out(state, norm, saved)
        return {**result, "words_note": _left_out_note(left_out)} if left_out else result
    if norm.adds_to_post:
        dropped = _added_to_post_missing(norm, saved)
        return {**result, "words_note": (
            f"You asked only to add to your post, but {len(dropped)} of its words are not in "
            "the new version."
        )} if dropped else result
    source = norm.plan.source_text
    # The words the planner's copy left out of the user's message are not in the post either.
    left_out = norm.keep_wording_left_out
    listed = ", ".join(f'"{word}"' for word in dict.fromkeys(left_out[:_LISTED]))
    missing = missing_words(source, saved, norm.keep_wording_labels)
    added = added_words(source, saved)
    if not (missing or added):
        return {**result, "words_note": _left_out_note(left_out)} if left_out else result
    missing += left_out
    from app.agents.tools.post_limits import counting_platform
    from app.services.post_length import post_length

    cap = norm.char_limit
    over = cap is not None and post_length(counting_platform(norm.content_platform), source.strip()) > cap
    limit = f" to fit the {cap}-character limit" if over else ""
    if missing and added:
        # Words replaced, not only cut (a typo fixed): "shortened" would be wrong.
        note = (f"You asked to keep every word, but your text was changed{limit}: "
                f"{len(missing)} of its words are not in the post, and it has {len(added)} "
                "words that are not in your text.")
    elif missing:
        note = (f"You asked to keep every word, but your text was shortened{limit}: "
                f"{len(missing)} of its words are not in the post.")
    else:
        note = f"You asked to keep every word, but the post has {len(added)} words that are not in your text."
    if left_out:
        note += f" Left out of your message: {listed}."
    return {**result, "words_note": note}

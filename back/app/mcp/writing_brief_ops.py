"""``get_writing_brief``'s work: the facts a host model needs to write or rework
a post the way Postory's Studio would, on one X, Threads or Bluesky account.

The host model writes; Postory supplies data (MCP sampling is deprecated and no
chat client offers it). Everything here is stated as a fact about the account,
the platform or Postory's own conventions, never as an order to the model
(the OpenAI and Anthropic directory rules).

* the voice pieces ``get_voice_profile`` already assembles (bio, the user's own
  writer instructions, style counters) — by calling it, so the two cannot drift;
* the platform's limits and thread support (``threads_util``,
  ``post_delivery_validation``: the same numbers ``create_draft`` validates);
* the user's past posts sharing the topic's words (``x_import_search``, a text
  search), falling back to the best recent ones when there
  is no topic or nothing matches;
* Studio's post conventions (``agents/shared/post_guidelines.py``) restated as
  facts, and for 2-3 variants one distinct idea each (``graph/pipeline/post_ideas.py``);
* lengths counted by ``services/post_length`` — the counter ``check_post``,
  draft validation and the publish ceiling use.

No link extraction: hosts fetch a page themselves, and the Studio's extractor
spends paid scraping on a free tool.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from app.mcp.auth import McpCaller
from app.mcp.common import ARCHIVE_PLATFORMS, read_scope_connections

#: Past posts returned as style references.
EXAMPLES = 5
#: Characters of one example's text.
EXAMPLE_CAP = 500

#: Facts about every post Postory's Studio writes (``post_guidelines``): no hook rule, no length ranges, one list
#: of clichés.
CONVENTIONS = (
    "The writer chooses the structure and the length: the content, the network and the author's usual length decide; "
    "a short idea is never padded, a rich one never squeezed, and a network's limit is a maximum, never a target.",
    "Plain text only: platforms show markdown symbols literally.",
    "A 1-2 sentence post is one line; 3+ sentences are split into short paragraphs with blank lines.",
    "Lists start each line with '-'; arrows are written '->'; no em dashes.",
    "No hashtags or emoji unless the user asked for them or their style counters show them.",
    "No invented personal stories, jobs, numbers, statistics, quotes or claims about named people: "
    "a number appears only when the user or the source gave it.",
    "The material's numbers stay exact, and none is invented.",
    "No stance, self-label ('building in public', 'just getting started'), plan, promise or closing line "
    "that commits the creator ('I'll report back') unless the user or the source said it; "
    "a tone word is no such fact.",
    "No preamble ('Here's your post'), no notes and no placeholders like [link] inside the post.",
    "No lead-in that says nothing or announces the point ('Here's the thing', 'The best part?'), no closing line "
    "that sums up or restates the post as a slogan, no closing question there only to draw comments.",
    "No contrast with something nobody claimed ('X isn't A, it's B', 'Not A. B.'), no stock frames ('Myth: X / "
    "Truth: Y', 'Nobody tells you...', 'X is a trap'), no forced sets of three, no row of fragments for drama "
    "('No X. No Y. Just Z.').",
)

#: Where a new post's link goes (``graph/pipeline/link_reply.py``).
LINK_FACT = (
    "A new post's link goes in one short final reply part, a lead line then the URL "
    "(a thread with a fixed part count: the end of its last part), unless the user wants it in the post."
)
#: Which language a new post is in (``graph/pipeline/plan_language.py``).
LANGUAGE_FACT = (
    "With no language named by the user, Studio writes a new post in the account's posting_language "
    "(account.posting_language; absent, the language most past posts are written in)."
)

#: What each Studio task keeps and changes (``WRITER_MODE_RULES``), as facts.
TASK_FACTS = {
    "create": (
        "Studio writes from the topic; with a source it summarises and adapts it, "
        "never copying it verbatim, and explains any tool, person or concept it names.",
        LINK_FACT,
        LANGUAGE_FACT,
    ),
    "format": (
        "Studio's Format keeps the user's wording, meaning and tone: it fixes typos and grammar "
        "and applies the conventions; it restructures or rephrases only when asked.",
        "A post over the limit gets the minimum cuts (filler, redundancy), keeping structure and key points.",
    ),
    "edit": (
        "Studio's edits change only what was asked (cut, translate, hook, call to action, emoji) "
        "and keep the rest of the post's wording.",
        "A translation keeps the post's structure and line breaks.",
    ),
    "thread": (
        "A Studio thread is one narrative split into parts published as a reply chain: each part adds one "
        "distinct point, never a promise by the creator they did not make.",
        "Each part is its own post, so the character limit applies per part.",
        "Parts are not numbered ('1/5'): the platform shows the sequence.",
        LINK_FACT,
        LANGUAGE_FACT,
    ),
}

VARIANT_IDEA_FACT = (
    "Each variant is built on its own distinct idea: what it says, not its form. A case, number or example "
    "comes from the given material; no invented biography."
)


def variants(count: int) -> dict:
    """The brief's block for 2-3 variants."""
    return {"count": count, "ideas": VARIANT_IDEA_FACT, "worn_openers": list(WORN_OPENERS)}


#: The checker, stated as a fact in every brief.
CHECKER_FACT = (
    "check_post counts each part the way the platform does (X: a link 23, an emoji 2) and, "
    "for a part over the limit, gives over_by, a target and the last sentence end that fits; "
    "Studio re-checks every post it writes until it fits."
)

WORN_OPENERS = (
    "Myth: X / Truth: Y", "X isn't A, it's B", "Nobody tells you...", "Everyone says X. It doesn't.",
)

def platform_facts(conn) -> dict:
    """One account's writing facts, from its network's registry entry:
    its limit, counting, thread rule and the notes a writer needs."""
    from app.mcp import networks
    from app.services.networks.catalog import text_tier
    from app.services.post_delivery_validation import MAX_PARTS
    from app.services.post_length import account_limit, counting_note

    platform = conn.platform
    provider = networks.provider(platform)
    limit = provider.text.advise_limit(conn) if provider else account_limit(platform)
    threads = provider is not None and provider.capability_state(conn, "thread") == "available"
    out: dict = {
        "name": platform,
        "max_chars_per_post": limit,
        "counting": counting_note(platform),
        "thread": {"supported": threads, "max_parts": MAX_PARTS if threads else 1,
                   "max_chars_per_part": limit},
    }
    if provider is None:
        return out
    name, text, notes = provider.network_name, provider.text, []
    if text.premium_limit is not None:
        out["premium"] = text_tier(provider, conn) == "premium"
        out["premium_max_chars"] = text.premium_limit
        notes.append(f"{name} publishes over {text.limit:,} characters only from Premium accounts.")
    if not provider.link_in_first_part:
        notes.append(f"Postory refuses a link in part 1 of a post on {name}; "
                     "a link goes in a later part.")
    notes += provider.writing_notes
    if text.max_links is not None:
        notes.append(f"At most {text.max_links} links per post.")
    if text.unit == "graphemes":
        notes.append("The limit counts graphemes (an emoji is one).")
    if text.counting == "mastodon_weighted":
        notes.append("A link counts as 23 and @user@server as @user.")
    if not threads:
        notes.append(f"One post per publish: no threads. {networks.media_rules([platform])}")
    if notes:
        out["notes"] = notes
    return out


def _example(item: dict) -> dict:
    text = item.get("text") or ""
    out = {"text": text[:EXAMPLE_CAP], "posted_at": item.get("timestamp") or item.get("posted_at")}
    if len(text) > EXAMPLE_CAP:
        out["text_truncated"] = True
    return out


def topical_examples(conn_id: UUID, query: str) -> list[dict]:
    """The account's past posts sharing the topic's words, most words first."""
    if not (query or "").strip():
        return []
    from app.database import SessionLocal
    from app.services.x_import_search import search_posts

    db = SessionLocal()
    try:
        items = search_posts(db, [conn_id], query, limit=EXAMPLES)
    finally:
        db.close()
    return [_example(i) for i in items if i.get("text")]


def account_part(caller: McpCaller, conn_uuid: Optional[UUID]) -> dict:
    """The account, its platform facts and, when read, its posting language (one DB
    session). ``posting_language`` is the stored fact a model read from the account's
    own posts (``graph/pipeline/account_language.py``); no code guesses it from the
    posts' letters and MCP starts no read. Unread (None) or no clear
    majority ("") leaves it out: the host model reads the past posts the brief carries."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        scoped, _ids, _h = read_scope_connections(db, caller, conn_uuid, ARCHIVE_PLATFORMS)
        conn = scoped[0]
        out = {
            "connection_id": str(conn.id),
            "handle": conn.platform_username,
            "platform": platform_facts(conn),
        }
        if conn.posting_language:
            out["posting_language"] = conn.posting_language
        return out
    finally:
        db.close()


def length_facts(source_text: str, platform: dict, task: str) -> dict:
    from app.services.post_length import post_length

    limit = platform["max_chars_per_post"]
    n = post_length(platform["name"], source_text)
    out = {"chars": n, "limit": limit}
    if n > limit:
        out["over_by"] = n - limit
        if task != "thread" and platform["thread"]["supported"]:
            out["parts_needed_as_thread"] = -(-n // limit)
    return out


__all__ = [
    "CHECKER_FACT",
    "CONVENTIONS",
    "TASK_FACTS",
    "WORN_OPENERS",
    "account_part",
    "length_facts",
    "topical_examples",
    "variants",
]

"""``check_post``'s work: deterministic facts about a post a host model wrote,
before anyone saves or publishes it. No LLM, no network, free.

* **length** per part, counted the way the platform counts it
  (``services/post_length``: X weighted, Threads characters, Bluesky
  graphemes) against the account's own limit (free X 280, Premium 25,000);
  an over-limit part gets its repair facts: ``over_by``, Studio's target
  (limit - 20, ``post_core.format_char_rejection``), the last sentence end
  that fits, and for a one-part post the sentence-boundary thread split;
* **publish_refusals** — what ``preflight_publish`` would refuse anyway
  (``post_delivery_validation.collect_part_issues``, the same collector);
* **findings** — markdown that shows literally, placeholders, part numbering,
  em dashes (Studio's conventions), figures not in the user's source;
* **entities** per part next to the account's own averages
  (``entities`` below);
* **duplicates** — the same text delivered on the account inside 24 hours
  (``publish/pacing``'s rule: a publish is refused) or a near copy of one of
  the account's recent posts.

Everything is a fact about the text, the account or the platform; nothing
here tells the model what to do.
"""

from __future__ import annotations

import difflib
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

from app.mcp import networks
from app.services.post_length import account_limit, counting_note, post_length, x_links

#: Studio's safety margin under a limit ("aim for under N-20").
TARGET_MARGIN = 20
#: Recent own posts read for the near-copy check and the style averages.
RECENT_POSTS = 50
#: SequenceMatcher ratio from which a text is a near copy.
NEAR_COPY = 0.85

_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"')\]»”]*\s+|\n+")
_MARKDOWN = re.compile(
    r"\*\*[^*\n]+\*\*|__[^_\n]+__|^#{1,6}\s|\[[^\]\n]+\]\((?:https?://|www\.)|^\s*\*\s|`[^`\n]+`",
    re.M,
)
# Placeholder syntax only ([name], {name}, {{name}}), never words such as TODO:
# the host model reads the post for anything else left unfinished.
_PLACEHOLDER = re.compile(r"\[[^\]\n]{1,40}\](?!\()|\{\{?[^}\n]{1,40}\}\}?")
_NUMBERING = re.compile(r"^\s*\(?\d{1,2}\s*/\s*\d{0,2}\)?[\s.:]|\s\(?\d{1,2}/\d{1,2}\)?\s*$")
_FIGURE = re.compile(
    r"(?<![\w.,/])[$€£]?\d+(?:[.,  ]\d+)*\s?(?:%|x\b|k\b|m\b|bn\b)?",
    re.I,
)
_STRIP_FOR_FIGURES = re.compile(r"https?://\S+|www\.\S+|[@#][\w.]+")


def _sentences_ends(text: str) -> list[int]:
    """Offsets where a sentence (or line) ends, the text's own end last."""
    ends = [m.start() for m in _SENTENCE_END.finditer(text)]
    return [e for e in ends if e > 0] + [len(text)]


def _word_ends(text: str) -> list[int]:
    return [m.start() for m in re.finditer(r"\s+", text) if m.start() > 0] + [len(text)]


def _longest_prefix(platform: str, text: str, limit: int, ends: list[int]) -> Optional[str]:
    best = None
    for end in ends:
        kept = text[:end].rstrip().rstrip(",;:-–—").rstrip()
        if kept and post_length(platform, kept) <= limit:
            best = kept
    return best


def clean_cut(platform: str, text: str, limit: int) -> Optional[dict]:
    """The text cut at the last sentence or line end that fits ``limit``;
    with none, at the last word end (never mid-word). Mechanical."""
    kept, at = _longest_prefix(platform, text, limit, _sentences_ends(text)), "sentence"
    if not kept:
        kept, at = _longest_prefix(platform, text, limit, _word_ends(text)), "word"
    if not kept:
        return None
    n = post_length(platform, kept)
    return {"text": kept, "chars": n, "drops_chars": post_length(platform, text) - n,
            "cut_at": at}


def _pieces(platform: str, text: str, limit: int) -> list[tuple[str, str]]:
    """``(piece, joint)``: sentences, a sentence over ``limit`` broken at word
    ends; ``joint`` is the break the text had before it (a line or a space)."""
    out, start = [], 0
    for end in _sentences_ends(text):
        raw = text[start:end]
        joint = "\n\n" if "\n" in raw[: len(raw) - len(raw.lstrip())] else " "
        piece = raw.strip()
        start = end
        while piece and post_length(platform, piece) > limit:
            head = _longest_prefix(platform, piece, limit, _word_ends(piece))
            if not head:
                return []
            out.append((head, joint))
            piece, joint = piece[len(head):].strip(), " "
        if piece:
            out.append((piece, joint))
    return out


def thread_split(platform: str, text: str, limit: int) -> Optional[dict]:
    """The text packed in order, at sentence ends (word ends inside a
    sentence over the limit), into parts that each fit. Mechanical."""
    parts: list[str] = []
    for piece, joint in _pieces(platform, text, limit):
        joined = f"{parts[-1]}{joint}{piece}" if parts else piece
        if parts and post_length(platform, joined) <= limit:
            parts[-1] = joined
        else:
            parts.append(piece)
    if len(parts) < 2:
        return None
    return {"parts": [{"text": p, "chars": post_length(platform, p)} for p in parts]}


#: Said once when a part is over: what the two fit candidates are.
REPAIR_NOTE = ("Suggested cuts are mechanical and fall at sentence or word ends, "
               "never mid-word; a rewrite under target_max may read better.")


def length_fact(platform: str, text: str, limit: int, *, allow_split: bool,
                advice: Optional[int] = None) -> dict:
    """``chars`` against ``limit``: ``fits``, and the repair facts when over.

    ``advice`` is the limit to write for when it is under the one the network
    accepts — an X account whose subscription we have not read (accepts
    25,000, written for 280): the fact carries ``advice`` and ``over_advice``,
    and ``fits`` stays judged against ``limit``, the accounts' ``text_max``.
    """
    n = post_length(platform, text)
    out: dict = {"chars": n, "limit": limit, "fits": n <= limit}
    if advice is not None and advice < limit:
        out["advice"] = advice
        out["over_advice"] = n > advice
    if platform == "x" and len(text) != n:
        out["plain_chars"] = len(text)
    if n > limit:
        out["over_by"] = n - limit
        out["target_max"] = max(limit - TARGET_MARGIN, 1)
        out["clean_cut"] = clean_cut(platform, text, limit)
        if allow_split:
            out["thread_split"] = thread_split(platform, text, limit)
    return out


def _figure_core(token: str) -> str:
    return re.sub(r"[^\d]", "", token)


def figures_not_in_source(parts: list[str], source_text: Optional[str]) -> dict:
    """Numbers in the post (2+ digits, or with %, x, k, m, a currency) and
    whether each appears in the user's ``source_text``."""
    found = []
    for index, part in enumerate(parts):
        for m in _FIGURE.finditer(_STRIP_FOR_FIGURES.sub(" ", part)):
            token = m.group(0).strip()
            core = _figure_core(token)
            if len(core) >= 2 or token[-1:].lower() in "%xkm" or token[:1] in "$€£":
                found.append((index + 1, token, core))
    if not found:
        return {}
    if not source_text:
        return {"figures": [{"part": p, "figure": t} for p, t, _ in found], "source_given": False}
    source_cores = {_figure_core(m.group(0)) for m in _FIGURE.finditer(source_text)}
    missing = [{"part": p, "figure": t} for p, t, c in found if c not in source_cores]
    return {"not_in_source": missing, "source_given": True} if missing else {}


def text_findings(parts: list[str]) -> list[dict]:
    out = []
    for index, part in enumerate(parts):
        n = index + 1
        if _MARKDOWN.search(part):
            out.append({"part": n, "code": "markdown",
                        "fact": "Markdown symbols (**, #, `, [text](url)) show literally on "
                                f"{networks.names(networks.publish_platforms(), 'and')}."})
        hit = _PLACEHOLDER.search(part)
        if hit:
            out.append({"part": n, "code": "placeholder",
                        "fact": f"'{hit.group(0)}' reads as a placeholder; it would publish as typed."})
        if len(parts) > 1 and _NUMBERING.search(part):
            out.append({"part": n, "code": "numbering",
                        "fact": "The part carries numbering like '1/5'; the platform already shows a thread's sequence. "
                                "Studio does not number parts."})
        dashes = part.count("—")
        if dashes:
            out.append({"part": n, "code": "em_dash", "count": dashes,
                        "fact": "Studio's conventions use no em dashes."})
    return out


def entities(platform: str, text: str) -> dict:
    from app.services.text_style import (
        _HASHTAG_RE,
        _LINK_RE,
        _MENTION_RE,
        _count_emoji,
    )

    links = len(x_links(text)) if platform == "x" else len(_LINK_RE.findall(text))
    return {
        "hashtags": len(_HASHTAG_RE.findall(text)),
        "mentions": len(_MENTION_RE.findall(text)),
        "links": links,
        "emoji": _count_emoji(text),
    }


def _publish_refusals(platform: str, conn, parts: list[str]) -> list[dict]:
    from app.services.post_delivery_validation import collect_part_issues

    stub_post = SimpleNamespace(per_connection_settings=None, social_connection_id=None,
                                reply_to_platform_post_id=None)
    target = conn or SimpleNamespace(id=None, platform=platform, platform_username=None)
    return [i.to_dict() for i in collect_part_issues(stub_post, target, parts, require_publish_permissions=conn is not None)]


def _duplicates(db, conn, parts: list[str], recent: list[dict]) -> list[dict]:
    from app.services.publish.pacing import account_delivery_instants, normalize_text

    out = []
    text = normalize_text(parts)
    now = datetime.now(timezone.utc)
    day = timedelta(days=1)
    same = [i.at for i in account_delivery_instants(db, conn.id, now - day, now + day)
            if i.text == text]
    if same:
        out.append({"code": "duplicate_within_24h", "until": (max(same) + day).isoformat(),
                    "fact": "The same text is already delivered or queued on this account inside 24 hours; "
                            "Postory refuses publishing it again before `until`."})
    best = 0.0
    for post in recent:
        other = normalize_text([post.get("text") or ""])
        if other:
            best = max(best, difflib.SequenceMatcher(None, text, other).ratio())
    if best >= NEAR_COPY and not same:
        out.append({"code": "near_copy_of_recent_post", "similarity": round(best, 2),
                    "fact": "The text is close to one of the account's recent posts."})
    return out


def _style(platform: str, recent: list[dict]) -> Optional[dict]:
    from app.services.text_style import text_style

    if not recent:
        return None
    raw = text_style(recent, platform=platform)
    keys = ("avg_length", "hashtag_per_post", "mention_per_post", "link_per_post", "emoji_per_post")
    out = {k: round(float(raw.get(k) or 0), 2) for k in keys}
    out["sample_size"] = len(recent)
    return out


def assemble(platform: str, limit: int, parts: list[str], conn, *,
             source_text: Optional[str], recent: list[dict], db=None) -> dict:
    provider = networks.provider(platform)
    allow_split = len(parts) == 1 and provider is not None and provider.capability_state(conn, "thread") == "available"
    part_facts = []
    for index, text in enumerate(parts):
        fact = {"part": index + 1, **length_fact(platform, text, limit, allow_split=allow_split)}
        fact["entities"] = entities(platform, text)
        part_facts.append(fact)
    body: dict = {
        "platform": platform,
        "counting": counting_note(platform),
        "limit_per_part": limit,
        "fits": all(p["fits"] for p in part_facts),
        "parts": part_facts,
        **({} if all(p["fits"] for p in part_facts) else {"repair_note": REPAIR_NOTE}),
        "publish_refusals": _publish_refusals(platform, conn, parts),
        "findings": text_findings(parts),
    }
    figures = figures_not_in_source(parts, source_text)
    if figures:
        body["figures"] = figures
    style = _style(platform, recent)
    if style:
        body["account_style"] = style
    if db is not None and getattr(conn, "id", None) is not None:
        dupes = _duplicates(db, conn, parts, recent)
        if dupes:
            body["duplicates"] = dupes
    return body


def check(caller, parts: list[str], conn_uuid, platform: Optional[str],
          source_text: Optional[str]) -> dict:
    """Resolve the account (or take the bare platform) and assemble the facts."""
    from app.database import SessionLocal
    from app.mcp.accounts import publish_platforms
    from app.mcp.common import read_scope_connections
    from app.mcp.scopes import SCOPE_DATA
    from app.services.voice_corpus import voice_post_texts

    if conn_uuid is None and platform:
        # No account: the bare platform's rules; "<id>_premium" is a network's
        # paid long-post limit (``networks.split_premium``: X Premium).
        name, premium = networks.split_premium(platform)
        limit = networks.provider(name).text.premium_limit if premium else account_limit(name)
        return assemble(name, limit, parts, None, source_text=source_text, recent=[])
    db = SessionLocal()
    try:
        scoped, _ids, _h = read_scope_connections(db, caller, conn_uuid, publish_platforms())
        conn = scoped[0]
        provider = networks.provider(conn.platform)
        limit = provider.text.advise_limit(conn)
        # The account's own posts are archive data: read only under its grant.
        recent = (voice_post_texts(db, conn.id, conn.platform, RECENT_POSTS)
                  if SCOPE_DATA in caller.scopes else [])
        body = assemble(conn.platform, limit, parts, conn, source_text=source_text,
                        recent=recent, db=db)
        account = {"connection_id": str(conn.id), "handle": conn.platform_username}
        if provider.text.premium_limit is not None:
            account["premium"] = limit == provider.text.premium_limit
        return {"account": account, **body}
    finally:
        db.close()


__all__ = ["assemble", "check", "clean_cut", "figures_not_in_source", "length_fact",
           "text_findings", "thread_split"]

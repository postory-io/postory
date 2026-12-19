"""Link eligibility and placement for newly written posts (narrowed).

The writer reads the source and classifies a link's purpose. An informational source
is material to adapt, not a destination to advertise. Code places only an eligible
structured link reply; it never infers intent from the post or source's words.
"""

import logging
import re
from typing import Any, Optional

from app.agents.graph.pipeline.schemas import NormalizedPlan, PostPlan, WriterOutput
from app.agents.shared.turn_quotes import quoted_this_turn
from app.services.threads_util import can_thread

logger = logging.getLogger(__name__)

LINK_IN_POST_NOTE = "link left in the post"


def normalize_link_mode(
    state: Any, plan: PostPlan, platform: Optional[str], preserve_shape: bool,
) -> tuple[bool, bool, str]:
    """Placement is separate from the writer's eligibility decision; explicit requests are quoted."""
    request = plan.link_request if quoted_this_turn(
        state, plan.link_request_quote, brief_ok=True, asked_ok=True) else "auto"
    in_post = request != "omit" and plan.link_in_post and quoted_this_turn(
        state, plan.link_in_post_quote, brief_ok=True, asked_ok=True)
    if in_post:
        request = "include"
    reply = (not preserve_shape and plan.sub_mode != "FORMAT" and request != "omit"
             and not in_post and (not platform or can_thread(platform)))
    return reply, in_post, request


def preserves_link_content(norm: NormalizedPlan) -> bool:
    """Formatting and rewriting preserve the user's existing text and thread shape."""
    return bool(norm.recreate_source_text or norm.details_rewrite_ids or norm.plan.sub_mode == "FORMAT")


def link_is_eligible(norm: NormalizedPlan, out: WriterOutput) -> bool:
    """A legacy or malformed purpose never authorizes an automatic added link."""
    return not preserves_link_content(norm) and norm.link_request != "omit" and (
        norm.link_request == "include" or out.link_purpose == "promotional")


def post_links(text: str) -> list[str]:
    """The links in ``text`` a reader would follow: X's link spans with a scheme,
    ``www.`` or a path — a bare name like "Claude.ai" is a product, not a link."""
    from app.services.post_length import x_links

    return [
        link for link in x_links(text or "")
        if "/" in link or link.casefold().startswith("www.")
    ]


def links_in_post(content: str, parts: Optional[list[str]], *, x_root: bool = False) -> list[str]:
    """Every link in the post; an eligible X root counts bare domains as its delivery price does."""
    from app.services.post_length import x_links

    return [link for i, text in enumerate(parts or [content])
            for link in (x_links(text) if x_root and i == 0 else post_links(text))]


def place_link_reply(
    norm: NormalizedPlan, content: str, parts: Optional[list[str]], link_reply: Optional[str],
    *, eligible: bool = False,
) -> tuple[str, Optional[list[str]]]:
    """(content, parts) with the writer's link reply in its place.

    On X the link goes in the first reply (second part), within a fixed count or
    inserted as one more part otherwise. Other networks keep their last-part
    placement. An explicit X main-post request puts it in the root instead.
    """
    link = (link_reply or "").strip()
    if not link or not eligible:
        return content, parts
    body = list(parts) if parts else [content]
    on_x = norm.content_platform == "x"
    if norm.link_reply and not (norm.is_thread and norm.thread_parts is not None):
        body.insert(1 if on_x else len(body), link)
    else:
        index = (0 if norm.link_in_post else min(1, len(body) - 1)) if on_x else -1
        body[index] = f"{body[index].rstrip()}\n\n{link}"
    return body[0], body if len(body) > 1 else None


def _without_url(text: str, url: str) -> str:
    """``text`` less ``url`` where it stands alone: on its own line or at the very end, after a finished sentence (or
    first). One inside a sentence or behind a lead ("Read more:") stays, as does a text of the URL alone."""
    alone = re.compile(
        rf"""(\A\s*|[.!?…]["'”’»)\]]*(?=[ \t]*\n|\s+{re.escape(url)}\s*\Z))\s*{re.escape(url)}[ \t]*(?=\n|\Z)""")
    kept = re.sub(r"\n{3,}", "\n\n", alone.sub(r"\1", text)).strip() if alone.search(text) else ""
    return kept or text


def drop_source_url(norm: NormalizedPlan, out: WriterOutput) -> WriterOutput:
    """The writer's answer less the fetched source's URL it closed the text with against its policy: nothing in its
    brief asks for it, and each rejection cost a writer run (twice on one thread). Only where
    ``post_runs._validate`` would reject it: never on an eligible or asked-for link, or the user's own text."""
    url = norm.source_url
    if not url or preserves_link_content(norm) or link_is_eligible(norm, out):
        return out
    texts = {"text": _without_url(out.text or "", url),
             "parts": [_without_url(p, url) if p else p for p in out.parts] if out.parts else out.parts}
    if texts == {"text": out.text or "", "parts": out.parts}:
        return out
    logger.info("[GRAPH:dispatch] the source URL the writer added on its own was dropped")
    return out.model_copy(update=texts)


def link_feedback(links: list[str], attempt: int, max_attempts: int) -> str:
    """The retry message for a URL left in the post while the link belongs in the reply."""
    return (
        f"The post text contains a link ({', '.join(links[:3])}). Links never go in `text` or "
        "`parts`: remove it from the post and return it in `link_reply` — a short lead line in "
        f"the post's language, then the URL. (attempt {attempt}/{max_attempts})"
    )


def link_brief_section(norm: NormalizedPlan) -> str:
    """What this post's brief says of links beyond the writer's standing policy (``writers.CREATE_RULES``: the
    writer reads the full source and decides whether a destination is promotional; an eligible link goes in
    ``link_reply``): the user's omit or include, a link kept in the post, a fixed part count, a first comment;
    a rewrite of the user's own text keeps its links. "" when the policy alone holds."""
    if preserves_link_content(norm):
        return "## The link\nKeep the text's own links where they are, in `text`; link_purpose=none, link_reply=null."
    lines = []
    if norm.link_request == "omit":
        lines.append("The user explicitly asked to omit links: link_purpose=none and link_reply=null.")
    elif norm.link_request == "include":
        lines.append("The user explicitly requested a link/citation: link_purpose=requested. Include the supplied "
                     "destination; source attribution is allowed.")
    if norm.link_request != "omit":
        if norm.link_in_post or not norm.link_reply:
            part = "first/root part" if norm.content_platform == "x" and norm.link_in_post else "last part"
            lines.append(f"An eligible link goes inside `text`, at its end (a thread: its {part}); link_reply=null.")
        elif norm.is_thread and norm.thread_parts is not None:
            placement = ("return the eligible link in `link_reply`; code adds it to the first reply "
                         "(second part), so leave room there." if norm.content_platform == "x"
                         else "the link ends its last part.")
            lines.append(f"The thread keeps its {norm.thread_parts} parts: {placement}")
    if norm.first_comment:
        # The user asked for a first comment, which the chat never adds (the
        # writer put the link under a "First comment:" label, published inside the post).
        lines.append(
            f"{norm.first_comment_why + '. ' if norm.first_comment_why else ''}The user asked for a "
            "first comment; the chat adds none. Never label the link or its lead 'First comment' "
            "(or the like, in any language): the link goes where your instructions and this section put it."
        )
    return "## The link\n" + "\n".join(lines) if lines else ""

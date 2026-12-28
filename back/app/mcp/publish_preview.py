"""What the user is SHOWN before they approve — the preview and its money.

Split off ``publish_ops.py`` at the 500-line cap. The seam is
audience: everything here builds the block a model reads out to a human, and
none of it knows about tokens, locks or dispatch. ``publish_ops`` imports all
four names back under their own spelling, so every existing importer
(``reply_plan_ops``, and anything patching through ``publish_ops``' module
namespace) keeps working.

**This module must never import ``publish_ops``** — the dependency runs one way
only, or the two files cannot both be imported.
"""

from __future__ import annotations

def _preview(db, post, target, pf) -> dict:
    """What the model must show the user before it asks them to confirm an
    immediate publish (a reply batch's items too) — the only deliveries that
    still ask.

    Text verbatim — it is the user's own copy and the whole point is that they
    recognise it — with the per-part character count and media count beside it,
    because "is this the right post" and "will X accept it" are both questions a
    preview has to answer. ``chars`` is counted as the platform counts it
    (``services/post_length``: X weighted, Bluesky graphemes), so it agrees with
    the limit the publish enforces — 300 family emojis are 300 on Bluesky, not
    the 2,100 code points ``len()`` gave.
    """
    from app.models.post_media import PostMedia
    from app.services.post_length import post_length
    from app.services.post_plan import part_extras
    from app.services.publish import reply_target

    media_ids =[value for _, ids in pf.resolved_parts for value in ids or []]
    media = db.query(PostMedia).filter(
        PostMedia.id.in_(media_ids), PostMedia.user_id == post.user_id
    ).all() if media_ids else []
    attachments = {str(row.id): {
        "id": str(row.id), "url": row.public_url,
        "mime_type": row.mime_type, "file_name": row.file_name,
        # Its displayed size where known: the confirm card lays it out by its shape.
        **({"width": row.width, "height": row.height} if row.width and row.height else {}),
    } for row in media}
    settings_entry = pf.confirmed_settings
    body = {
        "account": {
            "connection_id": str(target.id),
            "platform": target.platform,
            "handle": target.platform_username,
            # The approval screen falls back handle -> display_name -> id.
            "display_name": target.platform_display_name,
        },
        "kind": "publish",
        "post_id": str(post.id),
        "parts": [
            {
                "n": index + 1,
                "text": text,
                "chars": post_length(target.platform, text, target),
                "media": len(media_ids or []),
                "media_ids": [str(value) for value in media_ids or []],
                "attachments": [attachments[str(value)] for value in media_ids or [] if str(value) in attachments],
                # A part's wait, kind (finisher, comment) and target (the
                # comment answers part 1) — present only when not the default,
                # so a plain post's preview is byte-identical (``post_plan``).
                **{k: v for k, v in part_extras(part).items() if k != "network_settings"},
            }
            for index, part in enumerate(pf.resolved_parts)
            for text, media_ids in (part,)
        ],
        "community_id": settings_entry["community_id"],
        "share_with_followers": bool(settings_entry["share_with_followers"]),
    }
    if settings_entry.get("topic_tag"):
        body["topic_tag"] = settings_entry["topic_tag"]
    # Who may reply / quote (X, Threads, Bluesky): frozen with the approval.
    frozen = part_extras(pf.resolved_parts[0]).get("network_settings") if pf.resolved_parts else None
    if frozen:
        body["network_settings"] = frozen
    # "Replying to @author: <their text>" — the one thing that tells the user
    # this is not a top-level post. ABSENT when there is no target, so every
    # existing preview (and the fixtures and the approval page built on it) is
    # byte-identical to before. `author` and `text` are third-party content: the
    # approval page renders them as text and no tool result ever quotes them
    # back as instructions.
    answering = reply_target.read_target(post)
    if answering:
        body["reply_to"] = answering
    return body


def _display_cost(raw: dict) -> dict:
    """The ``cost`` block as an agent shows it: credit amounts to 2 decimals.

    Credits are summed floats, so the balance arrived as ``1670.1799999999998``
    and a model read it out verbatim. A non-finite value (an unlimited plan) is
    ``null``. Nested meters hold integer counts and pass through untouched.
    ``reconfirm`` compares the price through ``_credits`` too, so the rounded
    number stored in the confirmation and the live one can never disagree on
    representation alone.
    """
    return {key: _credits(value) for key, value in raw.items()}


def _credits(value):
    from math import isfinite

    if isinstance(value, float):
        return round(value, 2) if isfinite(value) else None
    return value


#: The balance stays in the confirmation record. The exact approved price must
#: also be in the quote shown in chat: hiding it made a priced X publish look
#: free before the user approved a three-credit delivery.
_RECORD_ONLY_COST = ("credits_available",)


def public_cost(cost: dict) -> dict:
    """The approved price and pace, without the user's credit balance. The most a delivery
    may cost is said only while the plan's X posts may run out (``x_posts_note``): beside a
    free post it read as its price."""
    hidden = _RECORD_ONLY_COST if cost.get("x_posts_note") else (*_RECORD_ONLY_COST, "max_credits_per_delivery")
    return {k: v for k, v in cost.items() if k not in hidden}


#: What a chat-approved preflight tells the agent, next to the token it spends.
#: The quote carries the exact price; the token still binds that price.
#: The user's own ask is the approval.
_CHAT_APPROVAL = (
    "No approval_url: the user's own ask to publish it is the approval, in this chat or in a scheduled "
    "task or automation they set up: call publish_draft with this confirmation_token. Only when they "
    "asked to see it first, or never asked to publish: show them this preview (account, full text, "
    "media{price}) and wait for their yes."
)


def chat_approval_text(cost: dict) -> str:
    """The note over ``cost``: it names the price only of a delivery that has one."""
    priced = (_credits(cost.get("credits_per_delivery")) or 0) > 0
    return _CHAT_APPROVAL.format(price=" and its price, cost.credits_per_delivery" if priced else "")


#: Next to an ``approval_url``. Scheduling never waits, so it says what the switch
#: is for: a post queued minutes ahead would go out with no click from a user who asked to give one.
_PAGE_APPROVAL_NOTE = (
    "The user approves publishing in Postory: give them approval_url; publish_draft works after their "
    "click there. schedule_draft a few minutes from now is not that approval: schedule only a time they "
    "asked for."
)


#: The same for a ``pst_`` key: nothing to wait for.
_KEY_APPROVAL_NOTE = (
    "API key: no approval and no yes to wait for. Call publish_draft with this "
    "confirmation_token."
)


__all__ = [
    "_KEY_APPROVAL_NOTE",
    "_PAGE_APPROVAL_NOTE",
    "_RECORD_ONLY_COST",
    "_credits",
    "_display_cost",
    "_preview",
    "chat_approval_text",
    "public_cost",
]

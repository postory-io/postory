"""Which store holds an account's voice corpus, and how much of it there is.

ONE decision, in a module that imports no LLM client, because its callers are
request paths: the chat session state (``session_connection_state``), the
account-settings endpoints (``account_voice``), the Home setup card and MCP read
it from here.

Since the voice is a text style profile and the gate is a POST
count: X, Threads and Bluesky all read the account-data archive
(``x_imported_posts``); vectors and ``user_post_embeddings`` play no part.
"""

from __future__ import annotations

from typing import Optional


def archive_voice(db, connection_id, platform: Optional[str]) -> bool:
    """Whether THIS connection's voice reads the account-data archive: every
    archive platform does (X, Threads, Bluesky); LinkedIn has none."""
    # Lazy: importing the `x_data` package runs its whole `__init__`.
    from app.services.x_data.classify import ARCHIVE_PLATFORMS

    return platform in ARCHIVE_PLATFORMS


def voice_corpus_counts(db, connection) -> tuple[int, int]:
    """``(posts, replies)`` with text in the archive THIS connection's voice reads;
    ``(0, 0)`` for a platform without one. The posts number is the voice-ready gate
    (``x_data.voice.VOICE_MIN_POSTS``)."""
    if not archive_voice(db, connection.id, getattr(connection, "platform", None)):
        return 0, 0
    from app.services.x_data.voice import voice_post_count, voice_reply_count

    return voice_post_count(db, connection.id), voice_reply_count(db, connection.id)


def voice_post_texts(db, connection_id, platform: Optional[str], limit: int) -> list[dict]:
    """The newest archive posts with text, as ``{text, media_type}`` dicts — what the
    voice profile is built from and what MCP ``get_voice_profile`` measures."""
    if not archive_voice(db, connection_id, platform):
        return []
    from app.services.x_data.voice import newest_post_texts

    return newest_post_texts(db, connection_id, limit=limit)

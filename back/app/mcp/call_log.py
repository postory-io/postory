"""The call log: the CONTENT of every MCP tool call and public API request, kept 30 days.

What an AI app or a script on a key sent (the arguments; a link to fetch without its query) and what Postory
answered (the stamped result, or the error body), one row per call in ``mcp_call_logs``; a ``/api/v1`` request
refused before any operation ran is a row too (``middleware/api_refusal_log``). A daily Postory-internal analysis reads it to find where
users get stuck, which capabilities are missing and which answers were bad.

This is NOT ``mcp_audit_events`` (``mcp/audit.py``). That table is the security
record of what an agent did, and its rule — no content, ever — stands
untouched. This one is a product-improvement log of content, so it is held to
three different rules:

1. **30 days, then gone** (``CALL_LOG_RETENTION_DAYS``, swept by
   ``tasks.retention.purge_mcp_junk``; the privacy policy says so).
2. **Read only by Postory's internal analysis.** No tool, prompt or resource
   ever reads it, so nothing stored here can re-enter a model's context as
   instructions.
3. **Best effort, like the audit row.** Serialisation and the write both run
   inside one guard; a failure is logged (``failure_kind=mcp_call_log_write``)
   and swallowed. A tool call never fails because its log could not be written.

Both texts are capped at ``MAX_TEXT_CHARS``: arguments over the cap are stored
as a truncated JSON string instead of a JSON object, a response as its first
``MAX_TEXT_CHARS`` characters; either sets ``truncated``.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional
from uuid import UUID

logger = logging.getLogger(__name__)

#: Product-improvement log, not a security record — see the module docstring.
CALL_LOG_RETENTION_DAYS = 30

#: Per text (arguments, response). A 25-part thread with its media URLs is far
#: under it; a whole archive page is not, and is cut.
MAX_TEXT_CHARS = 16_384


def _scrub(value: Any) -> Any:
    """Postgres refuses NUL in ``text`` and ``\\u0000`` in ``jsonb``."""
    if isinstance(value, str):
        return value.replace("\x00", "�")
    if isinstance(value, dict):
        return {str(k).replace("\x00", "�"): _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


#: Argument keys whose value is a capability, not content: a ChatGPT file
#: param's ``download_url`` is a signed link to the user's own file
#: (``attach_media_from_chat``). Stored as its host only, like the audit row.
_CAPABILITY_KEYS = frozenset({"download_url"})
#: Argument keys whose links a call fetches (or, a webhook's, sends to): a query may sign one. Stored without
#: it (``audit.bare_link``), in the sent arguments and where the answer repeats them; the path stays, it tells
#: what was sent (a page, a feed, a file).
_LINK_KEYS = frozenset({"url", "media", "media_urls"})
#: A single-use confirmation for a spend or a publish (``confirm_store``): a
#: bearer credential for 10 minutes, kept here as its length only — the audit
#: row's rule (``tools_publish._confirm_free_summary``), in sent arguments and
#: in the answer that minted it.
_TOKEN_KEYS = frozenset({"confirmation_token"})


def _token_mark(value: str) -> str:
    return f"[redacted:len={len(value)}]"


def _bare(value: Any, cut: dict[str, str]) -> Any:
    """``value`` of a :data:`_LINK_KEYS` argument, a link or a list of them; each link shortened is noted in ``cut``."""
    if isinstance(value, list):
        return [_bare(item, cut) for item in value]
    if not isinstance(value, str):
        return _redact(value, cut)
    if value.lstrip()[:1] in ("[", "{"):  # a form client's JSON string
        try:
            return json.dumps(_bare(json.loads(value), cut), ensure_ascii=False)
        except ValueError:
            pass
    from app.mcp.audit import bare_link

    bare = bare_link(value.strip())
    if bare != value.strip():
        cut[value.strip()] = bare
        return bare
    return value


def _redact(value: Any, cut: dict[str, str]) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in _CAPABILITY_KEYS and isinstance(item, str):
                from app.mcp.audit import url_host

                out[key] = f"[redacted:{url_host(item) or 'invalid'}]"
            elif key in _TOKEN_KEYS and isinstance(item, str) and item:
                out[key] = _token_mark(item)
            elif key in _LINK_KEYS:
                out[key] = _bare(item, cut)
            else:
                out[key] = _redact(item, cut)
        return out
    if isinstance(value, list):
        return [_redact(item, cut) for item in value]
    if isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
        # A form client sends `files` as a JSON string: redact inside it too.
        try:
            parsed = json.loads(value)
        except ValueError:
            return value
        redacted = _redact(parsed, cut)
        return redacted if redacted != parsed else value
    return value


def args_payload(kwargs: Any, cut: Optional[dict[str, str]] = None) -> tuple[Any, bool]:
    """``(jsonb value, truncated)`` for the arguments as sent, a capability
    link reduced to its host (``_CAPABILITY_KEYS``), a fetched one to its path
    (``_LINK_KEYS``; ``cut``, filled: each as sent and as kept)."""
    from pydantic_core import to_jsonable_python

    data = _scrub(_redact(to_jsonable_python(kwargs or {}, fallback=str), {} if cut is None else cut))
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= MAX_TEXT_CHARS:
        return data, False
    return text[:MAX_TEXT_CHARS], True


def _content_text(result: Any) -> str:
    """The text blocks of a ``ToolResult`` — an image block is named, not kept."""
    parts = []
    for block in result.content or ():
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(_text_without_secrets(text))
        else:
            mime = getattr(block, "mime_type", None) or getattr(block, "mimeType", None)
            parts.append(f"[{getattr(block, 'type', 'content')} {mime or ''}]".replace(" ]", "]"))
    return "\n".join(parts)


#: Answer keys whose value is a credential shown to the caller once — a
#: webhook's signing secret (``create_webhook``, ``rotate_webhook_secret``).
#: The model got it; this log never keeps it.
_SECRET_KEYS = frozenset({"secret"})


def _without_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key == "upload" and isinstance(item, dict) and isinstance(item.get("url"), str):
                # A presigned PUT link: whoever holds its query can write the file.
                from app.mcp.audit import bare_link

                out[key] = {**item, "url": bare_link(item["url"])}
            elif key in _SECRET_KEYS and isinstance(item, str):
                out[key] = "[redacted]"
            elif key in _TOKEN_KEYS and isinstance(item, str) and item:
                out[key] = _token_mark(item)
            else:
                out[key] = _without_secrets(item)
        return out
    if isinstance(value, list):
        return [_without_secrets(item) for item in value]
    return value


def _text_without_secrets(text: str) -> str:
    """A text block that is a JSON answer, with its credentials redacted; any
    other text as it is."""
    if text.lstrip()[:1] not in ("{", "["):
        return text
    try:
        parsed = json.loads(text)
    except ValueError:
        return text
    cleaned = _without_secrets(parsed)
    return text if cleaned == parsed else json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))


def response_payload(outgoing: Any, cut: Optional[dict[str, str]] = None) -> tuple[Optional[str], bool]:
    """``(text, truncated)`` for what the model received, with the links of
    ``cut`` (:func:`args_payload`) as the arguments keep them.

    An exception (the ``ToolError`` the wrapper raises, or a pre-wrapper
    refusal) is its message; a ``ToolResult`` its text blocks; anything else is
    serialised the way FastMCP serialises a tool's return value.
    """
    from fastmcp.tools import ToolResult
    from pydantic_core import to_json

    if outgoing is None:
        return None, False
    if isinstance(outgoing, BaseException):
        text = str(outgoing)
    elif isinstance(outgoing, str):
        text = _text_without_secrets(outgoing)
    elif isinstance(outgoing, ToolResult):
        text = _content_text(outgoing)
    else:
        text = to_json(_without_secrets(outgoing), fallback=str).decode("utf-8")
    for link in sorted(cut or (), key=len, reverse=True):
        text = text.replace(link, cut[link])
    text = _scrub(text)
    if len(text) <= MAX_TEXT_CHARS:
        return text, False
    return text[:MAX_TEXT_CHARS], True


def _uuid(value: Any) -> Optional[UUID]:
    if value is None or isinstance(value, UUID):
        return value
    return UUID(str(value))


def record(
    *,
    user_id: Any,
    tool: str,
    status: str,
    grant_id: Any = None,
    client_id: Optional[str] = None,
    error_code: Optional[str] = None,
    args: Any = None,
    response: Any = None,
    latency_ms: Optional[int] = None,
) -> None:
    """Write one call-log row. Synchronous — call it from a worker thread.
    Never raises: serialisation happens inside the guard too."""
    from app.database import SessionLocal
    from app.models.mcp_oauth import McpCallLog
    from app.services.mcp_client_names import client_name_for_grant

    db = SessionLocal()
    try:
        links: dict[str, str] = {}
        stored_args, args_cut = args_payload(args, links)
        text, text_cut = response_payload(response, links)
        grant = _uuid(grant_id)
        db.add(
            McpCallLog(
                user_id=_uuid(user_id),
                grant_id=grant,
                client_id=client_id[:64] if client_id else None,
                client_name=(client_name_for_grant(db, grant) or None),
                tool=str(tool)[:64],
                status=status[:16],
                error_code=error_code[:48] if error_code else None,
                args=stored_args,
                response_text=text,
                truncated=args_cut or text_cut,
                latency_ms=latency_ms,
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.error(
            "Failed to write MCP call log row (tool=%s status=%s)",
            tool,
            status,
            exc_info=True,
            extra={"failure_kind": "mcp_call_log_write"},
        )
    finally:
        db.close()

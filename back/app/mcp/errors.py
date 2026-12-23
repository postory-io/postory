"""One error vocabulary for every MCP tool.

Two halves:

* the failures **we** raise (``McpFailure`` and its three subclasses) — a
  denial, a cap, a dependency that is down. Each carries a machine ``code`` the
  client can branch on and an audit ``status``;
* the mapper ``to_tool_error`` that turns anything the shared service layer
  raises — ``HTTPException``, ``LimitExceeded``, ``ValueError`` — into the same
  shape, so a tool never leaks an HTTP status or a traceback to an agent.

The wire shape is a compact JSON string inside ``ToolError``:
``{"code": ..., "message": ..., "issues": [...]?, "hint": ...?}``. Agents parse
it; humans read the message.

**``message`` and ``hint`` never echo user input.** Both are always one of our
own strings (prompt-injection rule 5): a tool result, an error and an
``instructions`` block are the three places third-party text could re-enter the
model's context, and this is the one that would be easiest to forget. A
platform-supplied value — the X handle in ``acting_as.x``, the handles in an
``accounts`` choice list — may ride in a STRUCTURED sibling field, where it is
data the agent reads by key, exactly as ``list_accounts`` already publishes it.
It never enters a sentence.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Optional

from fastmcp.exceptions import ToolError

from app.edition_text import SELLS

#: The audit ``status`` values. ``ok`` is set by the registry on success.
#:
#: * ``error`` — OUR failure only: a bug, or a store, provider or dependency of
#:   ours that failed (:data:`OUR_FAULT_CODES`, an HTTP 5xx, an unexpected
#:   exception);
#: * ``refused`` — we declined a request the caller caused or can resolve: a
#:   bad argument, a missing record, a conflict, a plan or credit limit, an
#:   account to pick (nothing may call an
#:   expected refusal an error);
#: * ``denied`` — scope, pause, kill switch or auth; ``rate_limited`` — a
#:   per-window cap; ``timeout`` — the call ran past its budget.
AUDIT_STATUSES = ("ok", "error", "refused", "denied", "rate_limited", "timeout")

#: The statuses that are Postory's own failure — what every "errors" count,
#: alarm and ``$mcp_is_error`` reads. ``refused``, ``denied`` and
#: ``rate_limited`` are answers, not errors.
ERROR_STATUSES = ("error", "timeout")

#: The failure codes that are OUR fault, recorded ``error``; every other coded
#: refusal is ``refused`` (:func:`status_for_code`). Kept explicit and small so a
#: new caller-side code is a refusal by default.
#: An HTTP 5xx is ours whatever its code (``audit_status``), so a code listed
#: here is one that also reaches the audit without its status (wrapped in an
#: ``McpFailure``) or with a 4xx that is still ours (``telegram_outcome_unknown``,
#: 409: Telegram did not confirm the send).
OUR_FAULT_CODES = frozenset({
    "internal_error",            # the bare McpFailure default; any unexpected exception
    "internal",                  # an import run's own crash
    "temporarily_unavailable",   # Unavailable: Redis, the token store, the formatter model
    "storage_unavailable",       # R2 / the media store
    "token_check_unavailable",   # a network's token refresh endpoint is down
    "enqueue_failed",            # Celery would not take the job
    "dependency_failed",         # an earlier step of ours failed
    "media_delete_failed",       # R2 refused the delete
    "provider_busy",             # the X read wall (x_read_capacity): X's 429, or the cloud's data provider
    "telegram_unavailable",      # Telegram 5xx / unreachable
    "telegram_unreachable",
    "telegram_not_configured",   # the server has no bot token
    "telegram_outcome_unknown",  # Telegram did not confirm the send
    "discord_not_configured",
    "discord_unavailable",       # Discord 5xx / unreachable
    "discord_outcome_unknown",   # Discord did not confirm the send
    "tiktok_not_configured",
    "pinterest_not_configured",
    "pinterest_unavailable",     # Pinterest 5xx
})


def status_for_code(code: Optional[str]) -> str:
    """The audit status of a coded failure: ``error`` for our fault, else a
    caller-side answer. The one classification every writer shares (
    a structured code, never the message)."""
    if code == "rate_limited":
        return "rate_limited"
    if not code or code in OUR_FAULT_CODES:
        return "error"
    return "refused"

#: Failure codes that are a state the USER fixes, not a failed call: the
#: registry answers them as a normal (non-error) result carrying the same body
#: (``code``, ``message``, ``connect_url``, ``hint``), while the audit row and
#: call log still record the code. A directory review requires a successful
#: response for valid parameters, and "no X account yet" is not a fault.
#: ``unsupported_platform`` is a fact about the tool (an X-only product named a
#: Threads or Bluesky account, ``accounts._one_of``), not the user's mistake.
SETUP_STATES = frozenset({"no_x_account", "no_account", "unsupported_platform"})


def is_setup_state(exc: BaseException) -> bool:
    """Whether ``exc`` is one of our :data:`SETUP_STATES` refusals."""
    return isinstance(exc, McpFailure) and exc.code in SETUP_STATES


class McpFailure(Exception):
    """A failure we raise ourselves, with a machine code and an audit status.

    ``status`` follows the code (:func:`status_for_code`): ``refused`` unless the
    code is one of ours. The subclasses pin theirs.
    """

    code: str = "internal_error"

    @property
    def status(self) -> str:
        return status_for_code(self.code)

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        **fields: Any,
    ) -> None:
        if code is not None:
            self.code = code
        self.message = message
        #: Extra JSON-safe keys merged into the error body (``limit``,
        #: ``reset_at``, ``hint``, ``issues``, …).
        self.fields = {k: v for k, v in fields.items() if v is not None}
        super().__init__(message)

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.fields}


class Denied(McpFailure):
    """The caller may not do this — scope, kill switch, gate, account state."""

    code = "forbidden"
    status = "denied"


class RateLimited(McpFailure):
    """A per-user cap for this tool class is spent."""

    code = "rate_limited"
    status = "rate_limited"


class Unavailable(McpFailure):
    """A dependency the safety checks need is down, so the call fails closed."""

    code = "temporarily_unavailable"
    status = "error"


def remedy_for(code: Optional[str]) -> dict:
    """The link (and words) that let the USER clear this refusal, or ``{}``.

    Keyed on the machine code rather than added at each raise site, so the same
    refusal carries the same remedy wherever it is raised from — a plan gate's
    ``LimitExceeded`` and the ``McpFailure`` an MCP gate re-raises it as both
    arrive here. Fields set at the raise site win (``error_body``).

    Our own strings and settings-built URLs only (module docstring).
    """
    from app.mcp.links import accounts_url, buy_url_for_codes, media_library_url, purchase_links_allowed

    if code == "connection_suspended":
        url = accounts_url()
        return {
            "connect_url": url,
            "hint": (
                ("Tell the user to choose a larger plan, or disconnect "
                 if purchase_links_allowed() else "Tell the user to disconnect ")
                + f"another channel at {url}."
            ),
        }
    if code == "media_library_full":
        # No MCP tool deletes a library file: only the user
        # frees room, on the web; an /api/v1 client may delete.
        url = media_library_url()
        return {
            "library_url": url,
            "hint": f"Only the user deletes library files, in the Postory web app; they free room at {url}.",
            # REST deletes them itself (the API may): `v1_rest_text`.
            "hint_id": "media_library_full",
        }
    return buy_url_for_codes([code])


def remedy_for_codes(codes: Iterable[Optional[str]]) -> dict:
    """:func:`remedy_for` over the codes of a preflight's ISSUES, first wins.

    A refusal that is RAISED gets its remedy from ``error_body``; the same
    refusal returned as an issue never passes through it. ``preflight_publish``
    answers ``connection_suspended`` in ``issues[]`` without raising, so the
    link and the words that let the USER clear it were missing on exactly the
    body the agent shows them.

    ``setdefault`` per key, so a body that already carries a ``hint`` (the
    reconnect action's) keeps it, and codes with no remedy add nothing.
    """
    out: dict = {}
    for code in codes:
        for key, value in remedy_for(code).items():
            out.setdefault(key, value)
    return out


# Structured entitlement codes shared by raised failures and nested preflight
# issues. Never inspect user- or provider-authored prose to choose a remedy.
_ENTITLEMENT_MESSAGES = {
    "credit_limit": "This Postory account does not have enough credits for this action.",
    "trial_limit": "This Postory account is on a free trial, and the trial does not include more of this.",
    "plan_limit": "This is more than this Postory account's plan includes.",
    "connection_suspended": "This connected account is paused: it is past the channels the account's plan includes.",
    "publishing_limit": "This Postory account has reached its publishing limit.",
    "scheduled_posts_limit": "This Postory account has reached its scheduling limit.",
    "subscription_required": "This Postory account is not active, so it cannot do this now.",
    "read_only": "This Postory account currently has read-only access.",
}
_LIMIT_MESSAGE = "This action is unavailable under this Postory account's current limits."


def entitlement_message(code: str, message: str) -> str:
    """``message``, or its neutral words for a client that may show no purchase."""
    from app.mcp.links import purchase_links_allowed

    return message if purchase_links_allowed() else _ENTITLEMENT_MESSAGES[code]


#: What an app does with a delivery its account's owner must confirm on Postory's
#: preview page (TikTok's rules): a step for the user, no fault of the draft, so a
#: model neither edits the post nor calls again. The words fit MCP and REST alike.
CREATOR_CONFIRMS_HINT = (
    "Nothing is wrong with the draft. Once no other issue is left, give the user preview_url to open: "
    "they choose who sees the post and its other options there and confirm, and that schedules or publishes it. "
    "Until then nothing goes out or changes. Never open it yourself, and do not retry."
)


def _creator_confirms(body: dict) -> None:
    """The next step beside ``preview_url`` on a ``tiktok_consent_required`` body."""
    if body.get("code") == "tiktok_consent_required" and body.get("preview_url"):
        body.setdefault("hint", CREATOR_CONFIRMS_HINT)


#: The two ways out of a text over one account's limit, for the user to pick (the chat's: ``graph/pipeline/fit_offer``).
#: No tool name in it: MCP and REST alike.
TOO_LONG_HINT = (
    "Offer the user both ways and let them pick: split the text into parts for this account alone (its own entry in "
    "the draft's versions, every word kept) where the network takes threads, or shorten it. Then repeat this call."
)


def _too_long(body: dict) -> None:
    """The next step on a ``text_too_long`` issue."""
    if body.get("code") == "text_too_long":
        body.setdefault("hint", TOO_LONG_HINT)


def public_issues(issues: Iterable[Any]) -> list[dict]:
    """Render nested preflight issues under this client's commerce policy.

    All MCP preflight paths use this renderer. Preserve code/field and every
    non-entitlement issue; other clients retain the service's exact messages.
    """
    from app.mcp.links import purchase_links_allowed

    from app.mcp.account_choices_ops import issue_hint

    rows = [(issue, issue.to_dict()) for issue in issues]
    for issue, body in rows:
        issue_hint(issue, body)  # a setting the user must pick: how to fill it
        _creator_confirms(body)
        _too_long(body)
    if purchase_links_allowed():
        return [body for _, body in rows]
    from app.services.plan_limits import LimitExceeded

    for issue, body in rows:
        message = _ENTITLEMENT_MESSAGES.get(body.get("code"))
        if message is not None or isinstance(getattr(issue, "exc", None), LimitExceeded):
            body["message"] = message or _LIMIT_MESSAGE
    return [body for _, body in rows]


#: The attribute :func:`refusals_carry` sets on an exception it lets through.
_CARRIED = "_mcp_carried_fields"


@contextmanager
def refusals_carry(**fields: Any) -> Iterator[None]:
    """Every refusal raised inside carries ``fields`` in its body
    (:func:`error_body`; a raise site's own field of the same name wins), its
    class, code and status unchanged; a failure of ours (``internal_error``)
    carries none. ``edit_published_post``'s ``post_url`` once the post is known
    to be the user's (a network that takes no edit answered without it)."""
    try:
        yield
    except Exception as exc:
        try:
            setattr(exc, _CARRIED, {**fields, **(getattr(exc, _CARRIED, None) or {})})
        except AttributeError:  # an exception type with no attribute room
            pass
        raise


def error_body(exc: BaseException) -> dict:
    """The JSON body for ``exc`` — the single place the mapping lives — with any
    fields :func:`refusals_carry` gave a refusal."""
    body = _error_body(exc)
    carried = getattr(exc, _CARRIED, None)
    if carried and body.get("code") != "internal_error":
        body = {**carried, **body}
    return body


def _error_body(exc: BaseException) -> dict:
    """The JSON body for ``exc`` as its class and code map it."""
    if isinstance(exc, McpFailure):
        # Our raise sites already apply the client's policy and describe what
        # was saved or queued. Service prose is neutralized before wrapping.
        return {**remedy_for(exc.code), **exc.to_dict()}

    # Imported lazily: plan_limits pulls in the plan registry, and this module
    # is on the import path of every tool.
    from app.services.plan_limits import CreditShortfall, LimitExceeded, PlanLimit, TrialLimit

    if isinstance(exc, LimitExceeded):
        from app.mcp.links import purchase_links_allowed

        message = exc.upgrade_message if purchase_links_allowed() else (
            exc.includes if isinstance(exc, TrialLimit) else _ENTITLEMENT_MESSAGES.get(exc.code, _LIMIT_MESSAGE)
        )
        return {
            **remedy_for(exc.code),
            "code": exc.code,
            "message": message,
            # Which cap: one code can carry several (`media_library_full` is
            # `library_bytes` or `library_files`).
            "metric": exc.metric,
            "limit": exc.limit,
            "current": exc.current,
            "reset_at": exc.reset_at.isoformat() if exc.reset_at else None,
            **({"credits_needed": exc.cost, "credits_available": exc.balance} if isinstance(exc, CreditShortfall) else {}),
            **({"upgrade_message": exc.upgrade_message} if purchase_links_allowed() else {}),
            # The smallest plan that has it (``plan_limit``); a client that may show no
            # purchase is told no plan to buy, as its message is.
            **({"upgrade_to": exc.upgrade_to} if isinstance(exc, PlanLimit) and purchase_links_allowed() else {}),
        }

    from fastapi import HTTPException

    if isinstance(exc, HTTPException):
        detail = exc.detail
        coded = getattr(exc, "code", None)
        if (
            isinstance(detail, dict) and isinstance(coded, str) and coded
            and not any(detail.get(k) for k in ("message", "reason", "detail"))
        ):
            # A coded refusal whose detail is only ``{"code": …}`` (the AI image
            # hourly limit, ``images.jobs._require_hourly_room``): its code and
            # fields (``retry_after``) are the answer, never the reconnect
            # fallback below, which is for a detail that names nothing.
            from app.mcp.reconnect import RECONNECT_CODES, reconnect_for_codes

            if coded not in RECONNECT_CODES:
                fields = getattr(exc, "fields", None) or {}
                return {
                    **{k: v for k, v in fields.items() if v is not None},
                    **remedy_for(coded),
                    "code": coded,
                    "message": _CODED_MESSAGES.get(coded, "Postory refused this request."),
                }
        if isinstance(detail, dict):
            # The shape connectors care about most: the `x_reauth_required`
            # body an expired X token raises. Its own code wins, and anything
            # else shaped like it degrades to reconnect_required rather than a
            # bare 4xx an agent cannot act on.
            body = {
                "code": detail.get("code") or detail.get("type") or "reconnect_required",
                "message": str(
                    detail.get("message")
                    or detail.get("reason")
                    or detail.get("detail")
                    or "This account needs to be reconnected in Postory."
                ),
            }
            if detail.get("hint"):
                body["hint"] = str(detail["hint"])
            # A reconnect code carries the Accounts link and our instruction;
            # its hint replaces any the detail brought (`mcp/reconnect`).
            from app.mcp.reconnect import reconnect_for_codes

            body.update(reconnect_for_codes([body["code"]]))
            return body
        code = getattr(exc, "code", None)
        if isinstance(code, str) and code:
            # A coded refusal (`services/coded_http_error.CodedHTTPException`):
            # its own code is what an agent branches on, never the status's
            # generic one. Its named fields (a handle) ride as structured
            # siblings; a reconnect sentence is ours, because the server's
            # names the handle and no platform value enters a message.
            from app.mcp.reconnect import RECONNECT_CODES, reconnect_for_codes

            fields = getattr(exc, "fields", None) or {}
            body = {
                **{k: v for k, v in fields.items() if v is not None},
                **remedy_for(code),
                "code": code,
                "message": (
                    "This account needs to be reconnected in Postory."
                    if code in RECONNECT_CODES
                    else str(detail)
                ),
            }
            body.update(reconnect_for_codes([code]))
            _creator_confirms(body)
            return body
        return {
            "code": _CODE_BY_STATUS.get(exc.status_code, "request_failed"),
            "message": str(detail),
        }

    from pydantic import ValidationError

    if isinstance(exc, ValidationError):
        # A model built inside an operation (``CreatePostRequest``) refused a
        # value: pydantic's own text quotes the input, so never ``str(exc)``.
        from app.mcp.input_validation import validation_error_body

        return validation_error_body(exc)

    from app.services.llm.local_ai import source_error_in, subscription_error_in
    if source := source_error_in(exc):
        return {"code": source.code, "message": str(source)}
    if refused := subscription_error_in(exc):  # a local provider that cannot answer: its own line
        return {"code": "local_subscription_refused", "message": refused.user_message, "provider": refused.provider}

    if isinstance(exc, ValueError):
        return {"code": "invalid_argument", "message": str(exc)}

    # Anything else is a bug. The agent gets nothing but a code; the traceback
    # goes to product analytics from the registry's logger.error.
    return {
        "code": "internal_error",
        "message": "Something went wrong on Postory's side. Try again.",
    }


#: The sentence for a coded refusal that carries only its code (``error_body``).
_CODED_MESSAGES = {
    "rate_limited": "Too many of these requests in a short time. Try again after retry_after seconds.",
}

#: HTTPException status -> our code. Anything unlisted is `request_failed`.
_CODE_BY_STATUS = {
    400: "validation_failed",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    413: "too_large",
    422: "validation_failed",
    429: "rate_limited",
}


def audit_status(exc: BaseException) -> str:
    """Which audit ``status`` a raised exception is recorded under.

    ``error`` only for our own failure (:data:`AUDIT_STATUSES`): an unexpected
    exception, an HTTP 5xx, or a code in :data:`OUR_FAULT_CODES`. A plan or
    credit cap (``LimitExceeded``) is ``refused``: the user resolves it by
    buying or upgrading, and no time window lifts it the way a rate limit's does.
    """
    if isinstance(exc, McpFailure):
        return exc.status
    if isinstance(exc, TimeoutError):
        return "timeout"

    from app.services.plan_limits import LimitExceeded

    if isinstance(exc, LimitExceeded):
        return status_for_code(exc.code)

    from fastapi import HTTPException

    if isinstance(exc, HTTPException):
        code = getattr(exc, "code", None)
        if exc.status_code >= 500 or (isinstance(code, str) and code in OUR_FAULT_CODES):
            return "error"
        if exc.status_code in (401, 403):
            return "denied"
        if exc.status_code == 429:
            return "rate_limited"
        return "refused"

    from pydantic import ValidationError

    if isinstance(exc, (ValidationError, ValueError)):
        # ``error_body`` answers these ``invalid_argument`` / ``validation_failed``.
        return "refused"
    return "error"


def to_tool_error(exc: BaseException, extra: Optional[dict] = None) -> ToolError:
    """Map any exception to the ``ToolError`` an MCP client receives.

    ``extra`` is merged LAST — it is the registry's ``acting_as`` block, and no
    raise-site field may shadow the answer to "which account was this?".
    Deliberately not folded into ``error_body``: that also builds the nested
    per-item errors of ``bulk_drafts_ops`` / ``bulk_delivery_ops``, where a
    repeated block would be pure waste.
    """
    if isinstance(exc, TimeoutError):
        body = {
            "code": "timeout",
            "message": "Postory took too long to answer. Try a smaller request.",
        }
    else:
        body = error_body(exc)
    if extra:
        body = {**body, **extra}
    return ToolError(json.dumps(body, separators=(",", ":"), default=str))


# --------------------------------------------------------------------------- #
# Retired parameters
# --------------------------------------------------------------------------- #
#: Parameters a tool no longer honours but still DECLARES, keyed by
#: ``(tool, parameter)`` and worth ``(the tool that does it now, the sentence
#: that says so)``.
#:
#: Why declare a parameter only to refuse it: a client caches the tool catalog
#: it fetched when it connected, so an app connected before a deploy goes on
#: calling the old shape for as long as that cache lives. On 2026-09-20 a chat
#: session tried five times to send replies with ``create_draft(reply_to=…)``,
#: got pydantic's bare ``extra_forbidden`` back each time, and ended up pasting
#: ``x.com/intent`` links — the user saw "why it cant reply??" and nothing that
#: answered it. Keeping the parameter lets us answer in our own words, name the
#: tool that replaced it, and say the one thing that fixes it: only the USER can
#: reconnect the app, so the agent has to ask them. Declared, never advertised
#: (``advertised_schema``): a form client showed it as a "Retired" field.
RETIRED_PARAMS: dict[tuple[str, str], tuple[str, str]] = {
    ("create_draft", "reply_to"): (
        "answer_replies",
        "Replies are sent with `answer_replies`, not from a draft.",
    ),
    ("update_draft", "reply_to"): (
        "answer_replies",
        "Replies are sent with `answer_replies`, not from a draft.",
    ),
    # A schedule takes no preflight or token.
    ("preflight_publish", "scheduled_at"): (
        "schedule_draft",
        "Scheduling needs no preflight or confirmation: call `schedule_draft` "
        "with post_id and scheduled_at. `preflight_publish` is for publishing now.",
    ),
    # The import product is one 1-credit
    # refresh of the whole account; its counts, one-post walks and tokens went.
    **{
        ("preflight_import", name): (
            "start_import",
            "Full imports are retired: `start_import` refreshes the account as a "
            "whole, and `preflight_import` with no counts shows the price.",
        )
        for name in ("posts_count", "replies_count", "received_replies_count")
    },
    **{
        (tool, "post_ids"): (
            "start_import",
            "One post's replies are no longer fetched alone: `start_import` without "
            "post_ids refreshes the account, comments under the last week's posts included.",
        )
        for tool in ("preflight_import", "start_import")
    },
    ("start_import", "confirmation_token"): (
        "start_import",
        "Confirmation tokens are retired: `start_import` without a token refreshes "
        "the account.",
    ),
}

#: Parameters a tool still ACCEPTS but no longer advertises: an
#: alias folded into the parameter that replaced it, or a flag now ignored
#: (value ``""``). Zapier, Make and a ChatGPT app with a cached catalog keep
#: sending them and must keep working; a fresh catalog never shows them
#: (``advertised_schema``, ``server.register_tools``).
HIDDEN_PARAMS: dict[tuple[str, str], str] = {
    ("create_draft", "connection_id"): "connection_ids",
    ("create_draft", "for_several_accounts"): "",
    ("update_draft", "connection_id"): "connection_ids",
    # A schedule spends no token any more; a cached
    # catalog still sends the one its old schema required.
    ("schedule_draft", "confirmation_token"): "",
    # One draft holds every account now; its card covers them all.
    ("attach_media_from_chat", "also_post_ids"): "",
    # A refresh fetches the whole account, so a stream list, an
    # update/metrics mode or a metrics window asks for nothing it does not do
    # (`mode="import"` is refused in the body: `import_ops.retired_mode`).
    # Vector search went with too: a text search has no similarity.
    ("preflight_import", "mode"): "",
    ("preflight_import", "streams"): "",
    ("start_import", "mode"): "",
    ("start_import", "streams"): "",
    ("start_import", "days"): "",
    ("search_posts", "min_similarity"): "",
    ("search_replies", "min_similarity"): "",
    ("search_replies_by_parent", "min_similarity"): "",
    # A refresh does not fetch the user's own replies, so their
    # reads never start one; a cached catalog's `refresh` is accepted, unused.
    ("list_replies", "refresh"): "",
    ("search_replies", "refresh"): "",
    ("search_replies_by_parent", "refresh"): "",
    # Automatic updates went with: the tool refuses whatever it gets.
    **{
        ("update_import_settings", name): ""
        for name in (
            "connection_id", "autoupdate_enabled", "autoupdate_streams",
            "autoupdate_interval_days", "rewrite_existing",
        )
    },
}


#: Parameters only an edition that sells has (``edition_text.SELLS``): a limit in
#: credits. Elsewhere nothing is charged, so the catalog leaves them out and the
#: tool takes them as given and unused.
SOLD_PARAMS: frozenset[tuple[str, str]] = frozenset({("generate_post", "max_credits")})


def unadvertised(tool: str) -> frozenset[str]:
    """Every declared parameter of ``tool`` the catalog leaves out: retired
    ones (refused), hidden ones (accepted) and, where nothing is sold, the
    sold ones (accepted, unused)."""
    sold = () if SELLS else SOLD_PARAMS
    return frozenset(
        param for (name, param) in (*RETIRED_PARAMS, *HIDDEN_PARAMS, *sold) if name == tool
    )


#: Appended to every entry's sentence — the reason the caller is still sending
#: a parameter that no longer exists, and the remedy.
_STALE_CATALOG = (
    "If you do not see that tool, this app's tool list is cached from an older "
    "version — the user reconnects Postory in their AI app's settings."
)


def refuse_retired(tool: str, **supplied: Any) -> None:
    """Refuse a retired parameter before the tool does anything at all.

    Called as the first statement of the tool body, once per retired parameter
    the signature still declares. Nothing is written. An unset parameter is not
    a refusal — a client that never learned it must keep working.

    ``message_id`` (``retired.<tool>.<parameter>``) lets ``/api/v1`` say it
    in route words (``api/v1_rest_text``).
    """
    for name, value in supplied.items():
        if value in (None, ""):
            continue
        entry = RETIRED_PARAMS.get((tool, name))
        if entry is None:
            continue
        replacement, sentence = entry
        raise McpFailure(
            f"{sentence} {_STALE_CATALOG}",
            code="parameter_retired",
            parameter=name,
            use_tool=replacement,
            message_id=f"retired.{tool}.{name}",
        )

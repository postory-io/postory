"""The one "reconnect your account" action every MCP response carries.

A dead token (expired, revoked, or a legacy X OAuth 1.0a sign-in) cannot be
fixed by the agent: only the user can, on the Channels page. So wherever a tool
tells the agent an account needs reconnecting — a preflight issue, a refused
publish or schedule, a delivery that failed on the token, an account listing —
it also hands over the link and one instruction to show the user, and what still
works meanwhile: a model told only "reconnect" may conclude nothing is readable and
stop, though drafts and the stored archive never need the platform token.

Every call site goes through ``reconnect_action`` / ``reconnect_for_codes``, so
the wording lives here and nowhere else; the URL itself is ``links.accounts_url``
with every other page the MCP server links to. Our own strings only: the
hint never interpolates a handle or anything else a user or platform supplied
(``errors`` module docstring, prompt-injection rule 5).

MCP-side on purpose — ``services/publish/preflight`` and the web app's issue
dicts are untouched.
"""

from __future__ import annotations

from typing import Iterable, Optional

#: Every machine code that means "the user must reconnect this account":
#: the preflight issue codes (``reauth_required``, ``reconnect_required``) and
#: the structured 409 body ``x_connector_auth.require_x_oauth2`` raises.
RECONNECT_CODES = frozenset({"reauth_required", "reconnect_required", "x_reauth_required"})


def reconnect_url() -> str:
    from app.mcp.links import accounts_url

    return accounts_url()


def reconnect_action(
    platform: Optional[str] = None, *, auth_variant: Optional[str] = None,
    account: Optional[str] = None, on_cloud: bool = False,
) -> dict:
    """``{"reconnect_url", "hint"}`` — merge it into the response body.

    ``platform`` known (``list_accounts``): the link is that
    network's reconnect flow itself, the one ``get_connect_link`` answers for
    the account, rather than the Channels page and a button to find there;
    ``auth_variant`` picks an Instagram row's own way in and ``account`` (its
    connection id) the account the drawer starts on (``links.connect_url``)."""
    if platform is not None:
        from app.mcp.links import connect_url

        url = connect_url(platform, reconnect=True, auth_variant=auth_variant, account=account, on_cloud=on_cloud)
        start = (
            f"Give the user {url} (get_connect_link answers it too): they sign in to "
            "that account there to reconnect it."
        )
    else:
        url = reconnect_url()
        start = f"Go to {url} and click Reconnect on that account to update its token."
    return {"reconnect_url": url, "hint": f"{start} {_meanwhile(platform)}"}


def _meanwhile(platform: Optional[str]) -> str:
    """What still works until the reconnect — true per network.

    Posting always needs the user's grant. A data refresh needs it only on a
    network that reads with the user's token (``platform_run.TOKEN_READ_PLATFORMS``):
    Bluesky refreshes through its public AppView, and X through the cloud's data
    provider in the cloud (the open edition reads X with the account's token).
    No platform known (a publish refusal): only what holds on every network.
    """
    from app.services.x_data.classify import ARCHIVE_PLATFORMS
    from app.services.x_data.platform_run import TOKEN_READ_PLATFORMS

    if platform is None:
        return "Until then drafts and the stored archive stay readable; publishing waits."
    if platform not in ARCHIVE_PLATFORMS:
        return "Until then drafts stay readable; publishing waits."
    if platform in TOKEN_READ_PLATFORMS:
        return (
            "Until then drafts and the stored archive stay readable; publishing and "
            "data refreshes wait."
        )
    return (
        "Until then drafts and the stored archive stay readable and data refreshes "
        "still work; publishing waits."
    )


def reconnect_for_codes(codes: Iterable[Optional[str]]) -> dict:
    """``reconnect_action()`` when any code is a reconnect code, else ``{}``."""
    return reconnect_action() if any(code in RECONNECT_CODES for code in codes) else {}


def reconnect_for_delivery(body: dict) -> dict:
    """What to merge into a delivery status body (``publish/status``) when the
    account is why it cannot go out, else ``{}``.

    Two signals, either one enough: the connection's own state
    (``needs_reconnect``), and a ``failed`` row whose ``failure_code`` is a
    reconnect one (``error_summary.RECONNECT_FAILURE_CODES``). The second is not
    redundant. A dead token is marked at its source (a failed refresh sets
    ``token_status``), but an X 403 on a media upload fails the row as ``auth``
    and does NOT mark, because X answers 403 for refusals unrelated to the grant
    (``x_connector_media._raise_if_media_auth_error``). On that row
    ``needs_reconnect`` is false and only the code carries the fact. Only on
    ``failed``: the code is cleared on re-arm, but a row's status is the fact.
    The code, never the error text, decides. Not on a
    ``superseded`` row: the post reached that account after it, so its code is
    history (``mcp/superseded``); the connection's own state still counts.
    """
    from app.services.publish.error_summary import RECONNECT_FAILURE_CODES

    if body.get("needs_reconnect") or (
        body.get("status") == "failed"
        and not body.get("superseded")
        and body.get("failure_code") in RECONNECT_FAILURE_CODES
    ):
        return {"needs_reconnect": True, **reconnect_action()}
    return {}


__all__ = [
    "RECONNECT_CODES",
    "reconnect_action",
    "reconnect_for_codes",
    "reconnect_for_delivery",
    "reconnect_url",
]

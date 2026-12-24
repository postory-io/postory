"""Which AI app family a DCR client is: one row per app on Settings → AI apps.

A family is what the user would call "the same app". It is read from the two
things a client tells us at registration (RFC 7591): its self-declared
``client_name`` and its ``redirect_uris``. Nothing finer is available:

- claude.ai web, Claude Desktop and the Claude mobile apps share ONE connector,
  registered by Anthropic's backend as ``Claude`` with the redirect
  ``https://claude.ai/api/mcp/auth_callback``. Every re-add of the connector is a
  new DCR client (a new ``client_id``), and the MCP ``clientInfo`` one client
  sends mixes ``claude-ai``, ``Anthropic/ClaudeAI`` and ``Anthropic/Toolbox``
  (Product analytics ``$mcp_initialize``), so no signal tells web, desktop
  and mobile apart. The UI names the family "Claude (web, desktop, mobile)".
- ChatGPT web, desktop and mobile likewise share one ``ChatGPT`` client
  (``https://chatgpt.com/...``, clientInfo ``openai-mcp``).
- Gemini web registers as ``Google`` with a ``*.googleusercontent.com``
  redirect — the redirect, not the name, says it is Gemini.
- Claude Code (``Claude Code (<server name>)``), Codex, Cursor and the other
  local tools redirect to localhost, so their NAME decides; they are checked
  before the hosts.

Self-declared means unverified: a family groups rows for display, it never
grants or limits anything.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlsplit

from app.mcp.oauth_policy import NATIVE_CALLBACKS

OTHER = "other"

#: Products that redirect to localhost or a self-hosted origin: the name is
#: all there is, and it must win over a host rule (Claude Code is not claude.ai).
_LOCAL_NAMES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("claude_code", re.compile(r"\bclaude ?code\b")),
    ("codex", re.compile(r"\bcodex\b")),
    ("gemini_cli", re.compile(r"\bgemini ?cli\b")),
    ("cursor", re.compile(r"\bcursor\b")),
    ("vscode", re.compile(r"\bvs ?code\b|\bvisual studio code\b|\bcopilot\b")),
    ("windsurf", re.compile(r"\bwindsurf\b|\bcodeium\b")),
    ("n8n", re.compile(r"\bn8n\b")),
)

#: Redirect host (or a parent domain of it) → family.
_HOSTS: dict[str, str] = {
    "claude.ai": "claude",
    "claude.com": "claude",
    "chatgpt.com": "chatgpt",
    "openai.com": "chatgpt",
    "googleusercontent.com": "gemini",
    "gemini.google.com": "gemini",
    "grok.com": "grok",
    "x.ai": "grok",
    "make.com": "make",
    "zapier.com": "zapier",
}

#: Where each hosted app itself receives the code: (host, path prefix, family). Only such a callback backs a
#: name on the consent card (``redirect_identity``). A parent domain of ``_HOSTS`` never does: it also holds
#: hosts that hand what they receive to whoever made the hook, the page or the bucket (hooks.zapier.com,
#: hook.*.make.com, storage.googleusercontent.com), so anyone could register one under the app's name.
_CALLBACKS: tuple[tuple[str, str, str], ...] = (
    ("claude.ai", "/api/mcp/", "claude"),
    ("claude.com", "/api/mcp/", "claude"),
    ("chatgpt.com", "/connector", "chatgpt"),
    # Gemini's own connectors: no Google project of anyone else's has an underscore in its id.
    *(
        (f"oauth-redirect{stage}.googleusercontent.com", f"/{kind}/user_bound_custom-mcp-", "gemini")
        for stage in ("", "-sandbox", "-test")
        for kind in ("a", "r")
    ),
    ("grok.com", "/connectors-oauth-exchange-code", "grok"),
    ("www.make.com", "/oauth/cb", "make"),
    ("zapier.com", "/dashboard/auth/", "zapier"),
)

#: Hosted apps by name, when the redirect said nothing we know.
_HOSTED_NAMES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("chatgpt", re.compile(r"\bchat ?gpt\b|\bopenai\b")),
    ("gemini", re.compile(r"\bgemini\b|\bgoogle\b")),
    ("grok", re.compile(r"\bgrok\b|\bxai\b")),
    ("make", re.compile(r"^make(?: com)?$")),
    ("zapier", re.compile(r"\bzapier\b")),
    ("claude", re.compile(r"\bclaude\b|\banthropic\b")),
)


def _normalise(name: Any) -> str:
    text = str(name or "").strip().lower()
    # "Claude Code (postory)": the parenthetical is the server name the user
    # typed, never part of the product.
    text = re.sub(r"\s*\([^()]*\)\s*$", "", text)
    return re.sub(r"\s+", " ", re.sub(r"[-_.]+", " ", text)).strip()


def _host_family(uri: Any) -> Optional[str]:
    try:
        host = (urlsplit(str(uri)).hostname or "").lower()
    except ValueError:
        return None
    for domain, family in _HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return family
    return None


def client_family(client_data: Any) -> str:
    """The family of one registration blob (``mcp_oauth_clients.client_data``)."""
    data = client_data if isinstance(client_data, dict) else {}
    name = _normalise(data.get("client_name"))
    for family, pattern in _LOCAL_NAMES:
        if pattern.search(name):
            return family
    uris = data.get("redirect_uris")
    for uri in uris if isinstance(uris, list) else ():
        family = _host_family(uri)
        if family:
            return family
    for family, pattern in _HOSTED_NAMES:
        if pattern.search(name):
            return family
    return OTHER


#: Loopback callbacks: the code stays on the user's own machine (``oauth_policy.safe_callback``).
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


def _display_host(host: str) -> str:
    """ASCII form of a host, so a look-alike Unicode name is shown as what it is."""
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        return host.encode("ascii", "backslashreplace").decode("ascii")


def _name_family(name: Any) -> Optional[str]:
    text = _normalise(name)
    for family, pattern in (*_LOCAL_NAMES, *_HOSTED_NAMES):
        if pattern.search(text):
            return family
    return None


def _callback_family(host: str, path: str) -> Optional[str]:
    """The app whose own callback this is, else None. A path a browser would rewrite (``..``, an escape, a
    backslash) is no one's: it may leave the prefix it shows."""
    if "%" in path or "\\" in path or any(part in (".", "..") for part in path.split("/")):
        return None
    for known, prefix, family in _CALLBACKS:
        if host == known and path.startswith(prefix):
            return family
    return None


def redirect_identity(redirect_uri: Any, client_name: Any) -> tuple[Optional[str], bool, bool]:
    """Where an approval sends the authorization code, for the consent card:
    ``(host, local, name_verified)``.

    ``host`` is the callback's hostname in ASCII; ``local`` is a loopback callback or an
    app's own scheme (``NATIVE_CALLBACKS``): an app on the user's own computer. ``name_verified`` holds only when the
    callback is a known AI app's own (``_CALLBACKS``) and the self-declared
    ``client_name`` names that same app: the code goes to whoever receives the
    callback, so a name it does not back is shown as unverified."""
    try:
        parts = urlsplit(str(redirect_uri))
        raw = (parts.hostname or "").lower()
    except ValueError:
        raw = ""
    if not raw:
        return None, False, False
    if raw in _LOOPBACK or str(redirect_uri) in NATIVE_CALLBACKS:
        return raw, True, False
    host = _display_host(raw)
    family = _callback_family(host, parts.path) if parts.scheme == "https" else None
    return host, False, family is not None and _name_family(client_name) == family

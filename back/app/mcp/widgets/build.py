"""Build the widget HTML: one self-contained document per card, content-hashed.

No build step and no Node (the back image has none): each ``templates/<name>.html``
carries two markers, ``<!-- @inline _base.css -->`` and ``<!-- @inline _bridge.js -->``,
replaced here by the shared stylesheet and the host bridge, and optionally a third,
``<!-- @inline _kit.js -->`` — the shared card helpers (``window.PostoryKit``),
placed after the bridge it needs. A card without the kit marker renders exactly
as before (the posts and calendar cards do not carry it). The result is one
file with no external reference at all — no CDN, no webfont, no script URL — so
the only origins the iframe's CSP has to allow are the image hosts below (and,
for the upload card alone, Postory's own origin to connect to:
``connect_domains``).

**The hash is the cache-buster.** Claude and ChatGPT preload a template at
``tools/list`` and cache it by URI, so the URI must change whenever what the
host would render changes: the HTML *and* the resource ``_meta`` (a new CSP
entry is a different document to a host). ``ui://postory/<name>.<hash8>.html``.

Built once per process (``lru_cache``); ``register_widgets`` reads it at import.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from app import theme

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
BASE_CSS = "_base.css"
BRIDGE_JS = "_bridge.js"
KIT_JS = "_kit.js"
_CSS_MARKER = "<!-- @inline _base.css -->"
_JS_MARKER = "<!-- @inline _bridge.js -->"
_KIT_MARKER = "<!-- @inline _kit.js -->"

def _origin(url: Optional[str]) -> Optional[str]:
    """``scheme://host[:port]`` of an https URL, or None (also for userinfo)."""
    if not url:
        return None
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.netloc or "@" in parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def media_origins() -> list[str]:
    """Postory's own media origins: ``settings.r2_public_url``'s (where a draft's
    and the library's files live — ``PostMedia.public_url``,
    ``MediaAsset.public_url``) and each of ``settings.mcp_card_media_origins``
    (a tunnel in front of a dev MinIO, a media custom domain). Each must be a
    bare https origin: http, a path, userinfo or any ``*`` is dropped, so a
    setting can never open the cards to every host."""
    from app.config import settings

    out: list[str] = []
    r2 = _origin(settings.r2_public_url)
    if r2:
        out.append(r2)
    for raw in (settings.mcp_card_media_origins or "").split(","):
        value = raw.strip().rstrip("/")
        origin = _origin(value)
        if origin and origin == value and "*" not in origin and origin not in out:
            out.append(origin)
    return out


def resource_domains() -> list[str]:
    """The origins a card may load images from — each network's media CDN
    (its registry entry's ``media_origins``: avatars and imported media; a
    wildcard where its hosts vary) and Postory's own media (``media_origins``:
    the R2 bucket, and any configured extra origin).
    """
    from app.mcp import networks

    domains = networks.media_origins()
    for origin in media_origins():
        if origin not in domains:
            domains.append(origin)
    return domains


def csp_allows(url: str) -> bool:
    """Would the card's CSP load ``url`` — https, its origin listed, or its host
    under a ``https://*.<suffix>`` entry (CSP: one or more labels, never the
    bare suffix). A wildcard never matches a URL with userinfo or a port."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.netloc:
        return False
    domains = resource_domains()
    if f"https://{parts.netloc}" in domains:
        return True
    try:
        plain = parts.port is None and not parts.username and "@" not in parts.netloc
    except ValueError:
        return False
    host = parts.hostname or ""
    return plain and any(
        d.startswith("https://*.") and host.endswith(d[len("https://*"):]) for d in domains
    )


def widget_domain() -> Optional[str]:
    """``openai/widgetDomain`` — ChatGPT's directory-submission origin
    (``settings.mcp_widget_domain``, Postory's own domain). Empty sends none.

    ChatGPT only: ``_meta.ui.domain`` (MCP Apps / Claude) is host-specific and
    host-assigned, so a value chosen for ChatGPT could break the card there —
    it stays unset."""
    from app.config import settings

    value = (settings.mcp_widget_domain or "").strip()
    return value or None


def _read(name: str) -> str:
    return (TEMPLATES_DIR / name).read_text(encoding="utf-8")


#: The app tokens a card paints with — the chassis scale (globals.css :root and
#: .dark). Their values come from ``app.theme`` (the palette generated from
#: globals.css), written into ``_base.css`` at its ``/* @palette light */`` and
#: ``/* @palette dark */`` markers: a card carries no colour of its own (
#: the app palette only). ``destructive`` is the light theme's
#: red text (``_base.css`` --danger-text). Every token here is read by a card
#: (lint test): one no card reads any more is dropped, not written.
#: ``shell`` is the Postory mark's tile, ``mass`` a raised surface.
#: ``run`` is no status tag's (a tag's good is the accent): it
#: is the calendar cap's Published fill alone, beside ``spot-2`` (Publishing),
#: ``block-text`` (Failed) and ``surface-blush`` (Overdue), as the app's own
#: calendar paints them (``front/.../calendar/cards/cardStatus.ts`` CAP_COLORS),
#: and the ``surface-*-foreground`` tints are a label's dot (``LabelChip``
#: ``labelDotColor``). ``CARD_SHAPE`` — the heading weight
#: and the corner radius — comes the same way from ``theme.SHAPE``, written once
#: at the light marker (the dark block inherits it), so a site change to either
#: reaches the cards on regeneration. Fonts do not: the site's are webfont
#: variables and a card's CSP has no font-src, so ``_base.css`` keeps its own
#: system stacks (--disp, --mono).
#:
#: The landing's dark card palette (motion/components/apps/postory.tsx ``P``)
#: is the site's dark scheme to within a shade — bg = bg, card ~ card, raised
#: ~ mass, text ~ ink, dim = faint, lime = spot — so the cards take the site's
#: tokens and never a copy of the landing's.
CARD_TOKENS = (
    "bg", "panel", "mass", "ink", "dim", "faint", "line2",
    "spot", "spot-ink", "spot-text", "wait", "block", "idle", "destructive",
    "card", "brand", "shell",
    # The calendar's status caps and label dots (above).
    "spot-2", "run", "block-text", "surface-blush",
    "surface-lavender-foreground", "surface-mint-foreground", "surface-sage-foreground",
    "surface-blush-foreground",
)
#: The initials avatar's tones (``_kit.js`` avatar): ``--av-<tone>`` → ``-2``
#: (a 135° gradient) with ``-ink`` initials, from the LIGHT scheme in both
#: themes — the landing draws its avatar a light pastel on the dark card too.
#: The site's surface triples, and a clay from its aurora (the landing's).
AVATAR_TONES = {
    "clay": ("aurora-5", "aurora-3", "foreground-secondary"),
    **{t: (f"surface-{t}", f"surface-{t}-border", f"surface-{t}-foreground")
       for t in ("blush", "lavender", "mint", "sage")},
}
CARD_SHAPE = ("weight-display", "radius")
#: The networks' own colours on their tiles (``_kit.js`` netIcon) — a network's
#: brand, never the app palette, so kept here rather than in globals.css: the
#: values of the app's ``front/src/components/ui/platform-badge.tsx`` BRANDS.
#: X and Threads are "mono": black with a white glyph, as the landing draws
#: them (the motion kit's ``NetTile``) — the app's white-with-a-black-ring badge
#: read as a boxed glyph at a card's 17px — with a light hairline in dark so
#: black reads on the dark card. Written at the palette markers like the app
#: tokens, so a card's CSS names only ``var(--net-…)``.
NETWORK_COLOURS = {
    "net-glyph": "#ffffff",
    "net-bluesky": "#0560ff",
    "net-facebook": "#0866ff",
    "net-linkedin": "#0a66c2",
    "net-mastodon": "#6364ff",
    "net-pinterest": "#e60023",
    "net-snapchat": "#fffc00",
    "net-snapchat-ink": "#000000",
    "net-google-business": "#1a73e8",
    "net-telegram": "#26a5e4",
    "net-discord": "#5865f2",
    "net-youtube": "#ff0033",
    # Instagram's radial gradient stops.
    "net-ig-1": "#fdf497",
    "net-ig-2": "#fd5949",
    "net-ig-3": "#d6249f",
    "net-ig-4": "#285aeb",
}
NETWORK_MONO = {
    "light": {"net-mono": "#000000", "net-mono-ink": "#ffffff", "net-mono-ring": "transparent"},
    "dark": {"net-mono": "#000000", "net-mono-ink": "#ffffff", "net-mono-ring": "rgba(255, 255, 255, 0.16)"},
}
#: The fixed colours of the app's "being made" gradient (``front/src/components/chat/cards/pendingGradient.css``;
#: its other two are ``--spot`` and ``--spot-2``), the same in both themes: the generation card draws the chat's own
#: look, held to that file by the front's ``pendingGradient.card.test.ts``.
PENDING_COLOURS = {
    "pg-base": "#0f1514",
    "pg-3": "#2f6fd6",
    "pg-4": "#1f9d8a",
    "pg-shade": "rgb(0 0 0 / 0.5)",
}
_PALETTE_MARKERS = {"/* @palette light */": theme.LIGHT, "/* @palette dark */": theme.DARK}


def _base_css() -> str:
    """``_base.css`` with the palette written in at its two markers."""
    css = _read(BASE_CSS)
    for marker, scheme in _PALETTE_MARKERS.items():
        if marker not in css:
            raise ValueError(f"{BASE_CSS} must carry {marker}")
        light = scheme is theme.LIGHT
        lines = [f"  --{name}: {scheme[name.replace('-', '_')]};" for name in CARD_TOKENS]
        if light:
            lines += [f"  --{name}: {theme.SHAPE[name.replace('-', '_')]};" for name in CARD_SHAPE]
            lines += [f"  --{name}: {value};" for name, value in {**NETWORK_COLOURS, **PENDING_COLOURS}.items()]
            for tone, keys in AVATAR_TONES.items():
                for suffix, key in zip(("", "-2", "-ink"), keys):
                    lines.append(f"  --av-{tone}{suffix}: {theme.LIGHT[key.replace('-', '_')]};")
        mono = NETWORK_MONO["light" if light else "dark"]
        lines += [f"  --{name}: {value};" for name, value in mono.items()]
        css = css.replace(f"  {marker}", "\n".join(lines))
    return css


def render(template: str) -> str:
    """``template`` with the shared CSS and bridge inlined, and the kit when the
    template asks for it. Refuses a template missing the CSS or bridge marker —
    a card without the bridge renders nothing — and a kit placed before the
    bridge, which it needs at load."""
    return render_html(_read(template), template)


#: Where the registry's network facts are written into the bridge and the kit:
#: the post-page hosts a link may open (``_bridge.js``
#: POST_HOSTS) and each network's name, handle rule, hosts and aliases
#: (``_kit.js`` NETWORKS). A card names no network itself but in its icon.
_HOSTS_MARKER = "/* @post_hosts */ {}"
_NETWORKS_MARKER = "/* @networks */ {}"
#: Where the card's own Postory page is written in (``pages.HOME``).
_HOME_MARKER = "/* @home */ null"


def _bridge_js(widget: str = "") -> str:
    from app.mcp import networks
    from app.mcp.widgets import pages

    js = _read(BRIDGE_JS)
    if _HOSTS_MARKER not in js:
        raise ValueError(f"{BRIDGE_JS} must carry {_HOSTS_MARKER}")
    if _HOME_MARKER not in js:
        raise ValueError(f"{BRIDGE_JS} must carry {_HOME_MARKER}")
    hosts = json.dumps({h: 1 for h in sorted(networks.post_hosts())})
    return js.replace(_HOSTS_MARKER, hosts).replace(_HOME_MARKER, json.dumps(pages.home(widget)))


def _kit_js() -> str:
    from app.mcp import networks

    js = _read(KIT_JS)
    if _NETWORKS_MARKER not in js:
        raise ValueError(f"{KIT_JS} must carry {_NETWORKS_MARKER}")
    return js.replace(_NETWORKS_MARKER, json.dumps(networks.kit_data(), sort_keys=False))


def render_html(html: str, name: str) -> str:
    """``render`` on a template's text (the dev harness's kit page, which lives
    beside the harness, goes through the same markers)."""
    if _CSS_MARKER not in html or _JS_MARKER not in html:
        raise ValueError(f"{name} must carry both inline markers")
    if _KIT_MARKER in html and html.index(_KIT_MARKER) < html.index(_JS_MARKER):
        raise ValueError(f"{name}: the kit marker must follow the bridge marker")
    html = html.replace(_CSS_MARKER, f"<style>\n{_base_css()}</style>")
    html = html.replace(_JS_MARKER, f"<script>\n{_bridge_js(name.removesuffix('.html'))}</script>")
    if _KIT_MARKER in html:
        html = html.replace(_KIT_MARKER, f"<script>\n{_kit_js()}</script>")
    return html


#: The generation card beside the media card, for a host's old pointer to the latter (``stale_media``): each answer goes
#: to the card that draws it. The old tool list lets no card start a making, so the price is said yes to in the chat.
_BOTH_JS = """<script>
(function () {
  "use strict";
  var B = window.PostoryBridge, start = B.start, cards = {}, root = document.getElementById("root");
  function made(b) { return !!b && (b.status === "quote" || typeof b.generation_id === "string"); }
  /* An answer kept in a chat from before 4.8.0: the media card's own image modes. */
  function kept(p) {
    var status = { quote: "quote", pending: "pending", generated: "done", failed: "failed" }[p.mode];
    if (p.widget !== "media" || !status) return p;
    var out = Object.assign({}, p, { widget: "generation", kind: "image", action: "generate", mode: status === "quote" ? "quote" : "run" });
    if (out.mode === "run") out.items = [{ status: status, credits_charged: p.credits_charged, media: p.image, reason: p.reason }];
    return out;
  }
  B.start = function (card) {
    cards[card.name] = card;
    if (!cards.media || !cards.generation) return;
    root.removeChild(root.lastChild);  /* one skeleton */
    start({
      name: "media",
      fromRaw: function (b, args) { return (made(b) ? cards.generation : cards.media).fromRaw(b, args); },
      onResult: function (p) {
        p = kept(p);
        if (p.widget !== "generation") { cards.media.onResult(p); return; }
        delete p.start;
        cards.generation.onResult(p);
      },
      onError: cards.media.onError
    });
  };
})();
</script>
"""


def stale_media(media_html: str) -> str:
    """The media card that draws an AI image too. Until 4.8.0 ``generate_image`` hosted the media card, and ChatGPT
    keeps a connection's tool list until its user presses Refresh, so the card an old pointer names must draw what those tools answer today."""
    own = _read("generation.html")
    style = own[own.index("<style>"):own.index("</style>") + len("</style>")]
    script = own[own.rindex("<script>"):own.rindex("</script>") + len("</script>")]
    html = media_html.replace("</head>", f"{style}\n</head>", 1)
    at = html.rindex("<script>")
    end = html.rindex("</script>") + len("</script>")
    return html[:at] + _BOTH_JS + html[at:end] + "\n" + script + html[end:]


def connect_domains(connect: bool) -> list[str]:
    """The origins a card may call over the network: none, except the upload
    card's — Postory's own public origin (``settings.mcp_public_origin``), where
    ``/api/mcp/uploads`` answers."""
    if not connect:
        return []
    from app.config import settings

    origin = (settings.mcp_public_origin or "").rstrip("/")
    return [origin] if origin else []


def resource_meta(description: str, connect: bool = False) -> tuple[dict, dict]:
    """``(ui, legacy)`` — the ``_meta.ui`` block and ChatGPT's ``openai/*`` aliases.

    ``connectDomains`` is empty for every card that talks to Postory only
    through the host bridge (``tools/call``). The ONE card that reaches the
    network — ``media_upload``, ``connect=True`` — gets Postory's own origin
    and nothing else (``connect_domains``).
    """
    domains = resource_domains()
    connects = connect_domains(connect)
    ui: dict = {
        "csp": {"connectDomains": connects, "resourceDomains": domains},
        "prefersBorder": False,
    }
    legacy: dict = {
        "openai/widgetCSP": {"connect_domains": connects, "resource_domains": domains},
        "openai/widgetDescription": description,
        "openai/widgetPrefersBorder": False,
    }
    domain = widget_domain()
    if domain:  # ChatGPT's key only — ``ui.domain`` is the MCP Apps host's to assign
        legacy["openai/widgetDomain"] = domain
    return ui, legacy


@lru_cache(maxsize=None)
def built(name: str, template: str, description: str, connect: bool = False) -> tuple[str, str]:
    """``(uri, html)`` for one widget, hashed over the HTML and its meta."""
    html = render(template)
    ui, legacy = resource_meta(description, connect)
    digest = hashlib.sha256(
        (html + json.dumps([ui, legacy], sort_keys=True)).encode("utf-8")
    ).hexdigest()[:8]
    return f"ui://postory/{name}.{digest}.html", html


__all__ = [
    "KIT_JS",
    "TEMPLATES_DIR",
    "built",
    "connect_domains",
    "csp_allows",
    "media_origins",
    "render",
    "render_html",
    "resource_domains",
    "resource_meta",
    "stale_media",
    "widget_domain",
]

"""The card templates, read as source — the rules no render test would see.

A card runs inside a host's sandboxed iframe next to third-party text (post
bodies, reply text, X error strings) and a bridge that can call tools. The CSP
the host applies is the outer wall; these are the inner ones, and each is a
line whose breach would still render perfectly (design note §2c):

* no HTML sink and no code-from-string — third-party text goes in with
  ``textContent``, so ``<b>`` in a post stays the four characters it is;
* no network of its own — no ``fetch`` / XHR / socket / ``window.open``, and no
  URL literal outside the CSP's image origins; data arrives through the host.
  ONE exception: the upload card (``media_upload.html``) sends the
  user's chosen files by XHR to the payload's ``upload.url`` — Postory's own
  ``/api/mcp/uploads``, the one ``connectDomains`` origin its CSP allows;
* a card names only the read tools, and the bridge's allowlist IS the Python
  one (``WIDGET_READ_TOOLS``); the calendar has no cancel or reschedule;
* the palette is the app's: build.py writes ``app.theme`` (generated from
  ``front/src/app/globals.css``) into ``_base.css``, which holds no copy.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.mcp.registry import TOOL_MANIFEST
from app.mcp.widgets import PAYLOAD_KEY, WIDGET_ACT_ARGS, WIDGET_READ_TOOLS, WIDGET_START_TOOLS, WIDGET_WRITE_TOOLS, WIDGETS
from app import theme
from app.mcp.widgets.build import CARD_SHAPE, CARD_TOKENS, TEMPLATES_DIR, _base_css, _bridge_js, render
from app.mcp.widgets.payloads import ARG_KEYS, ARG_MAX_LEN, POST_HOSTS

SOURCES = sorted(p for p in TEMPLATES_DIR.iterdir() if p.suffix in {".html", ".js", ".css"})
BRIDGE = (TEMPLATES_DIR / "_bridge.js").read_text(encoding="utf-8")

#: Sinks and escapes, matched on the code with comments removed.
BANNED = {
    "innerHTML": r"\binnerHTML\b",
    "outerHTML": r"\bouterHTML\b",
    "insertAdjacentHTML": r"\binsertAdjacentHTML\b",
    "document.write": r"\bdocument\s*\.\s*write(ln)?\b",
    "eval": r"\beval\s*\(",
    "new Function": r"\bnew\s+Function\b",
    "string setTimeout": r"\bset(Timeout|Interval)\s*\(\s*[\"'`]",
    "fetch": r"\bfetch\s*\(",
    "XMLHttpRequest": r"\bXMLHttpRequest\b",
    "WebSocket": r"\bWebSocket\b",
    "EventSource": r"\bEventSource\b",
    "sendBeacon": r"\bsendBeacon\b",
    "window.open": r"\bwindow\s*\.\s*open\s*\(",
    "srcdoc": r"\bsrcdoc\b",
    "javascript: URL": r"javascript:",
    "external script": r"<script[^>]*\bsrc\s*=",
    "external stylesheet": r"<link[^>]*\bstylesheet\b",
    "@import": r"@import\b",
}

_COMMENTS = re.compile(r"/\*.*?\*/|<!--.*?-->|(?<![:\"'\\])//[^\n]*", re.S)
_URL = re.compile(r"https?://[^\s\"'`)<>]+")
_STRING = re.compile(r"\"([^\"\\\n]*)\"|'([^'\\\n]*)'")


def _code(text: str) -> str:
    """``text`` with comments stripped — a rule named in a comment is fine."""
    return _COMMENTS.sub(" ", text)


def _strings(text: str) -> set[str]:
    return {a or b for a, b in _STRING.findall(_code(text))}


#: The one networked card and the one network API it may use.
UPLOAD_CARD = "media_upload.html"


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_no_sink_no_network_no_code_from_strings(path: Path):
    code = _code(path.read_text(encoding="utf-8"))
    allowed = {"XMLHttpRequest"} if path.name == UPLOAD_CARD else set()
    hits = [name for name, pattern in BANNED.items() if name not in allowed and re.search(pattern, code)]
    assert not hits, f"{path.name}: {hits}"


def test_the_upload_card_sends_only_to_the_payloads_upload_url():
    """Its one XHR opens ``upload.url`` (+ a path under it), checked against
    Postory's own upload path first, with the upload token — never the page
    origin, a literal host, or anything the payload's other fields name."""
    code = _code((TEMPLATES_DIR / UPLOAD_CARD).read_text(encoding="utf-8"))
    assert len(re.findall(r"\bnew XMLHttpRequest\b", code)) == 1
    assert "xhr.open(method, upload.url + path)" in code
    assert re.findall(r"xhr\.open\(", code) == ["xhr.open("]
    assert "UPLOAD_URL.test(u.url)" in code and "\\/api\\/mcp\\/uploads$/" in code
    assert '"Bearer " + upload.token' in code
    # The token never leaves the request header: not drawn, not posted to chat.
    assert "textContent = upload" not in code and "followUp(upload" not in code
    assert "withCredentials" not in code


def test_the_upload_card_reads_an_answer_that_is_not_ours():
    """A refusal sent before the body was read can come back through
    nginx as a bare 502 page. The card retries a dropped or bare-5xx POST once,
    maps a bare 401 / 413 / 429 by status, and asks the body-less GET for any
    other bare answer's reason — never the generic line when a reason exists."""
    code = _code((TEMPLATES_DIR / UPLOAD_CARD).read_text(encoding="utf-8"))
    assert "var RETRY = { 0: 1, 502: 1, 503: 1, 504: 1 };" in code
    assert "if (!again && has(RETRY, res.status))" in code and "send(job, true)" in code
    assert "(!res.json && res.status === 401)" in code
    assert re.search(r"413: \"That file is larger than", code)
    assert re.search(r"429: \"Too many uploads", code)
    assert 'return call("GET", "").then(function (probe)' in code
    # A Remove the answer gives no reason for says it could not remove the
    # file, never the upload's "could not add" line (host).
    assert 'var NOT_REMOVED = "Postory could not remove this file. Try again.";' in code
    assert "return fallback || GENERIC;" in code
    remove = re.search(r"function removeItem\(item, btn\) \{(.*?)\n  \}\n", code, re.S).group(1)
    assert "failed(res, NOT_REMOVED)" in remove and "r.message || NOT_REMOVED" in remove
    assert "GENERIC" not in remove
    # The background read (refresh) has its own line too.
    assert "var NOT_LOADED = \"Postory could not load this card's files. Try again in a moment.\";" in code
    refresh = re.search(r"function refresh\(\) \{(.*?)\n  \}\n", code, re.S).group(1)
    assert "failed(res, NOT_LOADED)" in refresh and "GENERIC" not in refresh


def test_a_removed_file_leaves_no_added_row_behind():
    """Host (ChatGPT): after a successful Remove the file left "On
    this part" but its "Added" queue row stayed, with no Remove of its own. A
    landed job keeps the media ids its upload put on the card (every draft's,
    on a joined card), and every state the server answers — the upload, a
    Remove, the refresh read — drops the rows none of whose ids is still on
    the card. A failed Remove applies no state, so its row stays and its error
    shows in the card's banner."""
    code = _code((TEMPLATES_DIR / UPLOAD_CARD).read_text(encoding="utf-8"))
    on_success = code[code.index("if (res.status === 200 && K.isObj(res.body.media))"):code.index("job.fail(failed(res));")]
    assert "job.ids = [res.body.media.id].concat(results.map(" in on_success
    assert on_success.index("shown.push(job)") < on_success.index("writeState(res.body.state)")
    apply_state = re.search(r"function applyState\(s\) \{(.*?)\n  \}\n", code, re.S).group(1)
    assert "prune();" in apply_state and apply_state.index("prune();") < apply_state.index("renderLanded();")
    prune = re.search(r"function prune\(\) \{(.*?)\n  \}\n", code, re.S).group(1)
    assert "K.raw.rows(t.media)" in prune and ", landed)" in prune
    assert "job.ids.some(" in prune and "if (!on) job.row.remove();" in prune
    remove = re.search(r"function removeItem\(item, btn\) \{(.*?)\n  \}\n", code, re.S).group(1)
    ok, failed = remove.split("btn.disabled = false;", 1)
    assert "writeState(res.body.state);" in ok and "return;" in ok
    assert "writeState" not in failed and "notice(msg, true)" in failed
    # The notice is the kit's banner strip, red for a problem.
    assert '<div class="banner" id="notice" role="status" hidden></div>' in code
    assert 'K.notice($("notice"), text, null, bad)' in code


#: The SVG namespace the kit builds its icons in — a name, never fetched.
SVG_NS = "http://www.w3.org/2000/svg"


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_every_url_literal_is_a_csp_image_origin(path: Path):
    urls = [u for u in _URL.findall(path.read_text(encoding="utf-8")) if u != SVG_NS]
    assert not urls, (
        f"{path.name} names {urls}: a card reaches nothing by URL — data comes "
        "through the host, links come from the payload (links.py)"
    )


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_a_card_names_only_the_read_tools(path: Path):
    text = path.read_text(encoding="utf-8")
    named = _strings(text) & set(TOOL_MANIFEST)
    if path.name == "_bridge.js":
        named -= WIDGET_WRITE_TOOLS  # what confirm() and act() may call (below)
    if path.name == "generation.html":
        named -= set(WIDGET_ACT_ARGS)  # its buttons' acts
    assert named <= set(WIDGET_READ_TOOLS), f"{path.name} names {named - set(WIDGET_READ_TOOLS)}"
    called = set(re.findall(r"callTool\(\s*[\"']([^\"']+)", _code(text)))
    assert called <= set(WIDGET_READ_TOOLS), f"{path.name} calls {called}"


def test_the_bridge_allowlist_is_the_python_one():
    match = re.search(r"var READ_TOOLS = (\[[^\]]*\]);", BRIDGE)
    assert match and tuple(json.loads(match.group(1))) == WIDGET_READ_TOOLS
    key = re.search(r"var PAYLOAD_KEY = \"([^\"]+)\";", BRIDGE)
    assert key and key.group(1) == PAYLOAD_KEY
    # The bridge refuses anything else BEFORE it reaches the host.
    assert "READ_TOOLS.indexOf(name) < 0" in BRIDGE
    call = re.search(r"function callTool\(name, args\) \{(.*?)\n  \}", BRIDGE, re.S).group(1)
    assert call.index("args.refresh = false") < call.index("hostCall(name, args)")
    assert BRIDGE.count('request("tools/call"') == BRIDGE.count("oa.callTool(name, args)") == 1
    # The one way to start something: a trusted click, a start tool, its price's token and no other argument.
    starts = re.search(r"var START_TOOLS = (\[[^\]]*\]);", BRIDGE)
    assert starts and tuple(json.loads(starts.group(1))) == WIDGET_START_TOOLS
    confirm = re.search(r"function confirm\(ev, name, token\) \{(.*?)\n  \}", BRIDGE, re.S).group(1)
    assert "ev.isTrusted !== true || START_TOOLS.indexOf(name) < 0" in confirm
    assert "hostCall(name, { confirmation_token: token }, 110000)" in confirm
    # And the free acts of a finished file's buttons: a trusted click, a named tool, its arguments alone.
    acts = re.search(r"var ACT_ARGS = (\{.*?\});\n", BRIDGE)
    assert acts and {k: tuple(v) for k, v in json.loads(acts.group(1)).items()} == WIDGET_ACT_ARGS
    act = re.search(r"function act\(ev, name, args\) \{(.*?)\n  \}\n", BRIDGE, re.S).group(1)
    assert "ev.isTrusted !== true || !has(ACT_ARGS, name)" in act and "ACT_ARGS[name].indexOf(k) < 0" in act
    assert act.index("Promise.reject") < act.index("hostCall(name, args, 60000)")
    assert not {"scheduled_at", "confirmation_token", "connection_ids"} & {a for v in WIDGET_ACT_ARGS.values() for a in v}
    # Messages are taken only from the parent frame.
    assert "ev.source !== window.parent" in BRIDGE


def test_the_bridge_links_and_args_are_the_python_ones():
    # The hosts come from the registry, written in when the card is built.
    assert "var POST_HOSTS = /* @post_hosts */ {};" in BRIDGE
    post_hosts = re.search(r"var POST_HOSTS = (\{[^}]*\});", _bridge_js())
    assert post_hosts and set(json.loads(post_hosts.group(1))) == set(POST_HOSTS)
    keys = re.search(r"var ARG_KEYS = (\{.*?\});\n", BRIDGE)
    assert keys and {k: tuple(v) for k, v in json.loads(keys.group(1)).items()} == ARG_KEYS
    caps = re.search(r"var ARG_MAX_LEN = (\{.*?\}\});\n", BRIDGE)
    assert caps and json.loads(caps.group(1)) == ARG_MAX_LEN
    # A replayed string is dropped over the limit, never cut to a new value.
    assert ".slice(0, 200)" not in BRIDGE and "Array.from(v).length <= cap" in BRIDGE
    # Own-property lookups only: "https://constructor/" is no post host.
    assert "Object.prototype.hasOwnProperty.call(obj, key)" in BRIDGE
    assert "has(POST_HOSTS, u.hostname)" in BRIDGE and "POST_HOSTS[" not in _code(BRIDGE)
    # https only, no userinfo / port / backslash; the calendar origin by grant.
    assert 'u.protocol !== "https:"' in BRIDGE and '"http:"' not in BRIDGE
    assert "u.username || u.password || u.port" in BRIDGE
    assert "has(origins, u.origin)" in BRIDGE


CARD_TEMPLATES = sorted(spec.template for spec in WIDGETS.values())
#: Cards that replay their own call (sort / filter chips, "Load more").
REPLAYING = {"posts.html", "calendar.html", "received_replies.html", "my_replies.html"}
KIT = (TEMPLATES_DIR / "_kit.js").read_text(encoding="utf-8")
KIT_MARKER = "<!-- @inline _kit.js -->"


@pytest.mark.parametrize("name", CARD_TEMPLATES)
def test_a_card_takes_links_and_args_from_the_bridge(name: str):
    code = _code((TEMPLATES_DIR / name).read_text(encoding="utf-8"))
    assert "POST_HOSTS" not in code and "new URL(" not in code
    # A post link goes through B.postLink (X, Threads, Bluesky), directly or
    # through the kit's linkButton.
    assert ("B.postLink(" in code or "K.linkButton(" in code
            or (name in ("media.html", "generation.html", "voice.html") and "B.allowOrigin(" in code)
            # The elements card opens one page, ours, from the header's button (kit).
            or (name == "elements.html" and "{ label: \"Open elements\", url: p.link }" in code)
            # The upload card opens no link at all.
            or (name == UPLOAD_CARD and "openLink" not in code))
    if name in REPLAYING:
        assert "B.pickArgs(" in code


def test_the_calendar_has_no_write_control():
    html = (TEMPLATES_DIR / "calendar.html").read_text(encoding="utf-8")
    for tool in ("cancel_scheduled", "schedule_draft", "publish_draft", "bulk_deliveries"):
        assert tool not in html, tool
    assert not re.search(r"[\"'>](Cancel|Reschedule|Delete|Publish now)[\"'<]", html)


def test_reply_plan_footer_shows_the_price_and_a_minimum_spacing():
    # The chat yes is to a priced batch, so the card names the total.
    html = (TEMPLATES_DIR / "reply_answers.html").read_text(encoding="utf-8")
    assert 'credits(state.credits_total)' in html
    assert '"Nothing is sent yet — say yes in the chat to send " + plural(n, "delivery", "deliveries") + " for "' in html
    assert '"at least " + Math.floor(state.spacing_seconds / 60) + " min apart"' in html
    assert '"+ min apart"' not in html
    assert "out.credits_total = " in html


def test_raw_reply_outcome_labels_its_native_post_link():
    html = (TEMPLATES_DIR / "reply_answers.html").read_text(encoding="utf-8")
    assert "var permalink = B.postLink(l.permalink);" in html
    assert "platform: R.platform(permalink)" in html


@pytest.mark.parametrize("name", CARD_TEMPLATES)
def test_no_card_sends_unfollows_or_starts_anything(name: str):
    """Display-only (plan decision 3): no send, unfollow, start or pay control.
    The one approve affordance is a LINK to Postory's own approval page, on the
    reply card only — approving happens there, never in the card."""
    code = _code((TEMPLATES_DIR / name).read_text(encoding="utf-8"))
    assert not re.search(
        r"[\"'>](Send|Send now|Unfollow|Unfollow all|Start check|Run scan|Buy credits|Approve)[\"'<]", code
    ), name
    assert ("Approve in Postory" in code) == (name == "reply_answers.html"), name
    for tool in ("answer_replies", "start_profile_audit", "confirmation_token"):
        assert tool not in code, (name, tool)


def test_the_kit_calls_no_tool_and_keeps_its_documented_api():
    """The kit draws; it never calls a tool itself (a card does, through the
    bridge), and the names its header documents — what the sibling cards code
    against — are all exported."""
    code = _code(KIT)
    assert "callTool" not in code and "poller" not in code
    exported = re.search(r"window\.PostoryKit = \{(.*?)\n  \};", code, re.S).group(1)
    names = set(re.findall(r"^\s*(\w+):", exported, re.M))
    components = {"widget", "header", "postCard", "cardStrip", "netIcon", "netName", "avatar", "stateIcon",
                  "emptyState", "errorState", "postSkeleton", "fmtWhen", "fmtTime", "clockParts", "previewText",
                  "imageUrl",
                  "STATES", "metricIcon", "metricRow", "byline", "netId", "netRank", "who"}
    helpers = {"copyText", "fillText", "copy", "looksOld", "clamp", "linkButton", "notice", "append", "isObj", "freshLine", "raw"}
    # Exactly these: a helper no card uses any more is deleted, not kept.
    assert names == components | helpers, sorted(names ^ (components | helpers))
    for name in (components | helpers) - {"STATES", "raw"}:
        assert f"K.{name}(" in KIT, f"{name} is not in the kit's API header"
    # SVG is built node by node from constants, never parsed from a string.
    assert "createElementNS(SVG_NS" in code and "DOMParser" not in code


def test_the_kit_sets_only_safe_image_urls():
    """An image is https (the CSP picks the origins) or an inline raster — no
    other scheme reaches img.src, and a failed load leaves initials / no gap."""
    code = _code(KIT)
    body = _function_bodies(code, "imageUrl")[0]
    assert 'u.protocol === "https:"' in body and "data:(image\\/(png|jpeg|webp|gif)|video\\/mp4|audio\\/wav);base64," in body
    assert len(re.findall(r"\.src = ", code)) == 2
    # The second is a post's picture, or its video's own first frame: both through imageUrl.
    assert code.count("img.src = src;") == code.count('img.src = src || clip + "#t=0.1";') == 1
    assert code.count('addEventListener("error"') == 2


@pytest.mark.parametrize("name", CARD_TEMPLATES)
def test_the_kit_is_inlined_after_the_bridge(name: str):
    text = (TEMPLATES_DIR / name).read_text(encoding="utf-8")
    if KIT_MARKER in text:
        assert text.index("<!-- @inline _bridge.js -->") < text.index(KIT_MARKER)
        assert "window.PostoryKit" in text


@pytest.mark.parametrize("name", sorted(WIDGETS))
def test_a_built_card_is_one_self_contained_document(name: str):
    html = WIDGETS[name].html
    assert html == render(WIDGETS[name].template)
    assert "@inline" not in html
    assert "window.PostoryBridge" in html and f"--spot: {theme.LIGHT['spot']};" in html
    kit = KIT_MARKER in (TEMPLATES_DIR / WIDGETS[name].template).read_text(encoding="utf-8")
    # The bridge + (the kit) + the card, all inline.
    assert html.count("<script") == 2 + kit


# --------------------------------------------------------------------------- #
# Raw mode: a host that drops _meta gets the card from the tool's own JSON
# --------------------------------------------------------------------------- #
#: The raw body's own links — never read by a card: a Postory page or approval
#: link reaches a card only rebuilt by the server (payloads' ``links``).
RAW_URL_KEYS = ("approval_url", "report_url", "web_url")
#: What a fromRaw (and the ``raw*`` helpers it calls) never reads: no page link,
#: no poll target, no Load-more target, no newer run to follow.
_RAW_READS = re.compile(r"\.\s*(links|poll|load_more|in_progress)\b|\[\s*[\"'](links|poll|load_more|in_progress)[\"']")


def _function_bodies(code: str, name_pattern: str) -> list[str]:
    """Each ``function <name>(...) { ... }`` whose name matches, brace-matched."""
    bodies = []
    for match in re.finditer(r"function\s+(" + name_pattern + r")\s*\([^)]*\)\s*\{", code):
        depth, i = 1, match.end()
        while depth and i < len(code):
            depth += {"{": 1, "}": -1}.get(code[i], 0)
            i += 1
        bodies.append(code[match.start():i])
    return bodies


@pytest.mark.parametrize("name", CARD_TEMPLATES)
def test_every_card_reads_the_raw_json_without_links_or_polls(name: str):
    text = (TEMPLATES_DIR / name).read_text(encoding="utf-8")
    code = _code(text)
    assert "fromRaw: fromRaw" in code, f"{name}: no raw fallback — a host without _meta shows an error"
    bodies = _function_bodies(code, r"fromRaw|raw\w*")
    assert any(b.startswith("function fromRaw") for b in bodies), name
    for body in bodies:
        assert not _RAW_READS.search(body), (name, _RAW_READS.search(body).group(0))
        assert "allowOrigin" not in body and "openLink" not in body, name
    # Anywhere in the card: the raw body's own URLs are never named.
    for key in RAW_URL_KEYS:
        assert key not in text, (name, key)


def test_the_kit_raw_helpers_hold_no_link_and_raw_mode_never_polls():
    code = _code(KIT)
    helpers = code[code.index("function str(v, cap)"): code.index("window.PostoryKit")]
    assert "var raw = {" in helpers and not _RAW_READS.search(helpers)
    assert "allowOrigin" not in helpers and "openLink" not in helpers
    for key in RAW_URL_KEYS:
        assert key not in KIT and key not in BRIDGE, key


# --------------------------------------------------------------------------- #
# Palette drift: the card tokens ARE the app's
# --------------------------------------------------------------------------- #
def _block(css: str, selector: str) -> str:
    start = css.index(selector + " {")
    return css[start: css.index("\n}", start)]


@pytest.mark.parametrize("name", sorted(WIDGETS))
def test_the_card_palette_is_the_apps(name: str):
    html = WIDGETS[name].html
    light, dark = _block(html, ":root"), _block(html, ':root[data-theme="dark"]')
    for token in CARD_TOKENS:
        key = token.replace("-", "_")
        assert f"--{token}: {theme.LIGHT[key]};" in light, token
        assert f"--{token}: {theme.DARK[key]};" in dark, f"dark {token}"
    assert "@palette" not in html


def test_the_card_shape_is_the_sites():
    """The heading weight and the corner radius come from globals.css :root
    (theme_palette.json "shape"), never a hand copy: a site change reaches the cards."""
    shape = json.loads((Path(theme.__file__).with_name("theme_palette.json")).read_text(encoding="utf-8"))["shape"]
    root = _block(_base_css(), ":root")
    for token in CARD_SHAPE:
        assert f"--{token}: {shape[token]};" in root, token
    for source in SOURCES:
        css = _COMMENTS.sub("", source.read_text(encoding="utf-8"))
        for rule in re.findall(r"\.(?:band-title|compact-title|verdict-title)\s*\{[^}]*\}", css):
            if "font-weight" in rule:
                assert "font-weight: var(--weight-display)" in rule, (source.name, rule)
    assert "border-radius: var(--radius)" in _COMMENTS.sub("", (TEMPLATES_DIR / "_base.css").read_text(encoding="utf-8"))


def test_the_network_colours_are_written_in_never_kept_in_the_css():
    """The networks' tile colours (build.NETWORK_*) reach a card at the palette
    markers like the app's: _base.css names only var(--net-…), and every one it
    names is written, in light and (the mono pair) dark."""
    from app.mcp.widgets.build import NETWORK_COLOURS, NETWORK_MONO

    source = _COMMENTS.sub("", (TEMPLATES_DIR / "_base.css").read_text(encoding="utf-8")).lower()
    for value in (*NETWORK_COLOURS.values(), *NETWORK_MONO["light"].values(), *NETWORK_MONO["dark"].values()):
        if value.startswith("#"):
            assert value not in source, value
    built = _base_css()
    light, dark = _block(built, ":root"), _block(built, ':root[data-theme="dark"]')
    for name, value in NETWORK_COLOURS.items():
        assert f"--{name}: {value};" in light, name
    for scheme, block in (("light", light), ("dark", dark)):
        for name, value in NETWORK_MONO[scheme].items():
            assert f"--{name}: {value};" in block, (scheme, name)
    named = set(re.findall(r"var\(--(net-[\w-]+)\)", source))
    assert named and named <= set(NETWORK_COLOURS) | set(NETWORK_MONO["light"]), sorted(named)


def test_the_bridge_follows_the_hosts_theme():
    """MCP Apps hostContext.theme and its changes, ChatGPT's openai.theme and
    its set_globals event; the system scheme only when no host names one."""
    code = _code(BRIDGE)
    assert 'case "ui/notifications/host-context-changed":' in code and "mergeContext(params)" in code
    apply = _function_bodies(code, "applyTheme")[0]
    assert "isTheme(ctx.theme) ? ctx.theme : (oa && oa.theme)" in apply
    assert apply.index("prefers-color-scheme") > apply.index("isTheme(theme)")
    assert 'document.documentElement.setAttribute("data-theme", theme)' in apply
    assert "ev.detail.globals" in code and "ctx.theme = g.theme" in code


def test_the_base_css_holds_no_app_colour():
    """A colour the app sets lives in globals.css; _base.css only names it."""
    css = _COMMENTS.sub("", (TEMPLATES_DIR / "_base.css").read_text(encoding="utf-8")).lower()
    copies = {v for v in (*theme.LIGHT.values(), *theme.DARK.values()) if v in css}
    assert copies == set(), f"_base.css repeats app colours {sorted(copies)}: use var(--token)"


_CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_COLOUR_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|oklch|oklab|lab|lch)\(")


def _css_of(source: Path) -> str:
    """The CSS a source carries: the whole of _base.css, a template's <style>."""
    text = source.read_text(encoding="utf-8")
    if source.suffix == ".css":
        return _COMMENTS.sub(" ", text)
    return _COMMENTS.sub(" ", "\n".join(re.findall(r"<style>(.*?)</style>", text, re.S)))


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_a_card_colours_only_through_the_palette(path: Path):
    """No colour literal in any card's CSS or JS (a hex, rgb(), hsl()…), and
    every token a card reads is one build.py writes or one _base.css defines:
    a token the generator dropped (``--run``) would paint nothing, silently."""
    code = _code(path.read_text(encoding="utf-8"))
    css = _css_of(path)
    assert not _COLOUR_LITERAL.findall(css), f"{path.name}: colour literal in CSS"
    if path.suffix == ".js":
        assert not re.findall(r"[\"']#[0-9a-fA-F]{3,8}[\"']|\brgba?\(", code), f"{path.name}: colour literal in JS"
    base = _base_css()
    defined = set(CARD_TOKENS) | set(CARD_SHAPE) | set(re.findall(r"--([\w-]+)\s*:", base))
    defined |= set(re.findall(r"--([\w-]+)\s*:", css)) | {"font-sans"}
    used = set(re.findall(r"var\(--([\w-]+)", code))
    assert used <= defined, f"{path.name} reads undefined tokens {sorted(used - defined)}"


def test_every_card_token_is_read():
    """build.py writes only the app tokens a card paints with: one no card,
    kit rule or dev gallery reads any more is dropped from CARD_TOKENS."""
    read = set()
    for path in SOURCES:
        read |= set(re.findall(r"var\(--([\w-]+)", _code(path.read_text(encoding="utf-8"))))
    assert set(CARD_TOKENS) <= read, sorted(set(CARD_TOKENS) - read)


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_the_lime_fill_is_never_text_or_a_line(path: Path):
    """The accent by role, as on the site: --spot is a FILL (a background, or
    the border of a box it fills); text, icons and thin lines (borders, rules,
    outlines, meters) read --spot-text. Lime text or a lime rule on the cream
    ground is unreadable (the lime accent)."""
    for selector, body in _CSS_RULE.findall(_css_of(path)):
        decls = dict(
            (k.strip(), v.strip()) for k, v in (d.split(":", 1) for d in body.split(";") if ":" in d)
        )
        fills = any(re.search(r"var\(--spot\)", v) for k, v in decls.items() if k.startswith("background"))
        for prop, value in decls.items():
            if not re.search(r"var\(--spot\)", value) or prop.startswith("background"):
                continue
            assert prop.startswith("border") and fills, f"{path.name} {selector.strip()}: {prop} reads --spot"


def test_a_status_tag_has_its_meanings_and_no_green():
    """Status by meaning only: good is the accent, a problem
    --block, running neutral — no green (--run), no per-tool colour, and no
    tone a card can no longer draw."""
    css = _COMMENTS.sub(" ", (TEMPLATES_DIR / "_base.css").read_text(encoding="utf-8"))
    rules = {sel.strip(): body for sel, body in _CSS_RULE.findall(css)}
    ok = rules[".pk-tag.is-ok"]
    assert "var(--spot-text)" in ok and "var(--spot)" in ok
    assert "var(--danger-text)" in rules[".pk-tag.is-bad"]
    assert "var(--danger-text)" in rules[".pill-bad"]
    # --run (green) is the app calendar's Published cap (cardStatus.ts CAP_COLORS)
    # and a label the user coloured "run": the calendar card's alone, never a
    # pill, never _base.css.
    assert "var(--run)" not in css
    for source in SOURCES:
        code = _code(source.read_text(encoding="utf-8"))
        readers = {sel.strip() for sel in re.findall(r"([^{}]+)\{[^{}]*var\(--run\)", code)}
        assert readers <= ({".cal-cap-published", ".cal-dot-run"} if source.name == "calendar.html"
                           else set()), (source.name, readers)
    tones = set()
    for source in SOURCES:
        code = _code(source.read_text(encoding="utf-8"))
        tones |= set(re.findall(r"\bpill-(\w+)", code))
        tones |= set(re.findall(r"\[\"(\w+)\", \"[^\"]+\"\]", code)) & {"accent", "info", "ok", "warn", "bad", "live"}
    assert tones - {"", "ok", "warn", "bad", "live"} == set(), sorted(tones)


# --------------------------------------------------------------------------- #
# the raw fallback cuts prose as the server does, at its caps
# --------------------------------------------------------------------------- #
#: Prose a fromRaw reads -> the cap the server's payload builder gives it
#: (payloads_replies 1000).
RAW_PROSE = {
    "received_replies.html": ("R.text(i.text)", "R.text(parent.text)", "R.text(mine.text)"),
}


@pytest.mark.parametrize("name", sorted(RAW_PROSE))
def test_a_raw_fallback_cuts_prose_on_a_word_at_the_servers_cap(name: str):
    raw = _function_bodies(_code((TEMPLATES_DIR / name).read_text(encoding="utf-8")), "fromRaw")[0]
    for call in RAW_PROSE[name]:
        assert call in raw, (name, call)
    # A plain slice never takes the prose fields back.
    assert not re.search(r"R\.str\((pl|a|w|x|i|parent|mine)\.(summary|detail|fix|text)\b", raw), name
    assert not re.search(r"R\.str\(x,", raw), name


def test_the_kit_exposes_the_word_cut_beside_the_plain_slice():
    code = _code(KIT)
    assert "str: str, text: text," in code
    cut = code[code.index("function text(v, cap)"): code.index("function num(v)")]
    # The marks cap_text writes, and the cap counts them.
    assert '" …"' in cut and '"…"' in cut and "limit / 2" in cut


def test_a_reply_card_quotes_its_parent_with_the_word_cut():
    """The parent quote is cut as cap_text cuts (never mid-word) and
    marked "…" once — a server cut already ends in "…"."""
    received = _code((TEMPLATES_DIR / "received_replies.html").read_text(encoding="utf-8"))
    assert "K.raw.text(parent.text, QUOTE_SHOWN)" in received and "QUOTE_SHOWN = 160" in received
    mine = _code((TEMPLATES_DIR / "my_replies.html").read_text(encoding="utf-8"))
    assert "K.raw.text(parentText(parent), 200)" in mine
    assert "K.clamp(parentText(p), 200)" in mine
    marked = _function_bodies(mine, "parentText")[0]
    assert 'text.charAt(text.length - 1) !== "…"' in marked
    for name in ("received_replies.html", "my_replies.html"):
        code = _code((TEMPLATES_DIR / name).read_text(encoding="utf-8"))
        # No hand-made cut: a code-point slice glued to "…", or a flag glued to "…".
        assert not re.search(r"\.slice\(0, \d+\)\.join\(\"\"\)\s*\+", code), name
        assert not re.search(r"text_truncated \? \"…\"", code), name


def test_reply_outcome_reads_as_a_snapshot_with_planned_times():
    # The host keeps the outcome card as a saved snapshot. It says
    # when its status was read, a queued time is a plan (never an ETA), and the
    # only way to a current status is asking the AI app — no control re-sends.
    html = (TEMPLATES_DIR / "reply_answers.html").read_text(encoding="utf-8")
    assert 'state.replayed ? "Status at retry" : "Status when sent"' in html
    assert '"Scheduled for " + B.fmtDate(line.scheduled_at) : "Queued"' in html
    assert '"Queued · "' not in html
    assert "Latest status" not in html
    assert ">Ask your AI app for the current status.<" in html
    assert 'note.hidden = !(state.phase === "outcome" && counts && counts.queued);' in html
    assert "Date.now" not in html and "new Date()" not in html


@pytest.mark.parametrize("path", [p for p in SOURCES if p.suffix in {".js", ".html"}], ids=lambda p: p.name)
def test_no_local_variable_hides_a_function_it_calls(path: Path):
    """A ``var who = …`` in a function that also calls ``who(…)`` throws
    ("who is not a function") and the card draws nothing: the var is hoisted
    over the whole function. Each function, its own declarations only."""
    code = _code(path.read_text(encoding="utf-8"))
    named = set(re.findall(r"function\s+(\w+)\s*\(", code))
    for body in _function_bodies(code, r"\w+"):
        inner = re.sub(r"function\s+\w*\s*\([^)]*\)\s*\{", "{", body[body.index("{") + 1:])
        for name in named:
            if re.search(rf"\bvar {name}\s*=", inner) and re.search(rf"(?<![\w.]){name}\s*\(", inner):
                pytest.fail(f"{path.name}: a local `var {name}` hides the function {name}() it calls")


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_no_card_draws_a_sparkle_icon(path: Path):
    """No sparkle "AI" icon anywhere in the product. The front's noSparkleIcons.test.ts
    reads only its own imports; a card writes its icons as paths, and one came in that way: held by name and by the
    path lucide's sparkle(s) and wand share."""
    code = _code(path.read_text(encoding="utf-8"))
    assert not re.search(r"sparkle|auto_?awesome", code, re.I), path.name
    assert "M9.937 15.5" not in code and "M20 3v4" not in code, path.name

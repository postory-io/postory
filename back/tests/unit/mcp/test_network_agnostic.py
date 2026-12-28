"""The MCP surface is network-agnostic: a new network is its
registry entry (``services/networks``) plus one icon in the card kit, and
nothing else in ``app/mcp``.

* (a) no list, map, regex alternation or per-network switch of network ids is
  written in ``app/mcp`` or the card templates outside the allowlist;
* (b) every registry network has its icon, tile and brand colour in the kit;
* (c) a made-up registry entry flows through the names, descriptions,
  payloads and cards, and a capability its entry lacks is refused with the
  registry's own reason.
"""

from __future__ import annotations

import ast
import json
import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.mcp import networks
from app.mcp import server as _server  # noqa: F401  # tool texts fill at import: never under a test's `fake` entry
from app.mcp.errors import McpFailure
from app.mcp.widgets import build
from app.services.networks import registry
from app.services.networks.base import Capabilities, MediaRules, NetworkProvider, TextRules
from app.services.networks.catalog import WRITING_ONLY_LIMITS
from app.services.networks.settings_models import NetworkSettings

MCP = Path(networks.__file__).resolve().parent
TEMPLATES = build.TEMPLATES_DIR


def _ids() -> set[str]:
    """Every spelling of a network the registry knows, and Studio's writing-only ones."""
    out = set(WRITING_ONLY_LIMITS)
    for p in registry.PROVIDERS.values():
        out |= {p.platform, *p.aliases}
    return out


# --------------------------------------------------------------------------- #
# (a) no network list in MCP code
# --------------------------------------------------------------------------- #
#: (file, function) pairs that may switch on network ids, each for a reason
#: no registry field holds. Keep it short.
SWITCH_ALLOWLIST = {
    # The received-replies reader's per-network data gaps (Threads gives no
    # counts on others' replies; Bluesky no views): what the services reader
    # stores per network. A network gets replies only by a new services reader.
    ("received_ops.py", "_platform_gaps"),
}
#: Python files outside the scan: dev harness fixtures (made-up accounts on
#: each network, for shots) and this module's own reader of the registry.
SKIP_DIRS = ("widgets/dev",)


def _python_offenders(root: Path = MCP) -> list[str]:
    ids = _ids()
    alternation = re.compile(
        rf"(?<![\w-])({'|'.join(map(re.escape, ids))})\|({'|'.join(map(re.escape, ids))})(?![\w-])"
    )
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if any(rel.startswith(d) for d in SKIP_DIRS):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            where = f"{rel}:{getattr(node, 'lineno', '?')}"
            if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
                if any(isinstance(e, ast.Constant) and e.value in ids for e in node.elts):
                    found.append(f"{where} a collection of network ids")
            elif isinstance(node, ast.Dict):
                if any(isinstance(k, ast.Constant) and k.value in ids for k in node.keys):
                    found.append(f"{where} a map keyed by network id")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                compared = {
                    c.value for sub in ast.walk(node) if isinstance(sub, ast.Compare)
                    for c in (sub.left, *sub.comparators) if isinstance(c, ast.Constant) and c.value in ids
                }
                if len(compared) >= 3 and (path.name, node.name) not in SWITCH_ALLOWLIST:
                    found.append(f"{where} {node.name} switches on {sorted(compared)}")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and any(
                # Two spellings of one network (``x|twitter``) are its hosts, not a list.
                networks.canonical(a) != networks.canonical(b) for a, b in alternation.findall(node.value)
            ):
                found.append(f"{where} a regex alternation of network ids")
            if isinstance(node, ast.stmt) and not isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.If, ast.For, ast.While,
                       ast.With, ast.Try)
            ):
                named = {s.value for s in ast.walk(node) if isinstance(s, ast.Constant) and s.value in ids}
                if len(named) >= 2:
                    found.append(f"{where} one statement names {sorted(named)}")
    return sorted(set(found))


def test_no_network_list_in_mcp_python():
    offenders = _python_offenders()
    assert not offenders, (
        "A network list or switch in app/mcp — read it from the registry "
        "(app/mcp/networks.py; a new field on NetworkProvider if it lacks one):\n"
        + "\n".join(offenders)
    )


def _strip_icon_map(js: str) -> str:
    """``_kit.js`` without its one network icon map (NET_ICONS)."""
    start = js.index("var NET_ICONS = {")
    end = js.index("\n  };", start)
    return js[:start] + js[end:]


def _template_offenders() -> list[str]:
    ids = _ids()
    quoted = re.compile(rf"""["']({'|'.join(map(re.escape, ids))})["']""")
    # An object key or a property: "x" alone is too common (SVG x:, pos.x).
    named = sorted(i for i in ids if i != "x" and re.fullmatch(r"[a-z_]+", i))
    keyed = re.compile(rf"(?<![\w.-])({'|'.join(named)})\s*:(?!:)")
    prop = re.compile(rf"\.({'|'.join(named)})\b")
    css_tile = re.compile(r"\.pk-net-([a-z_]+)")
    found: list[str] = []
    for path in sorted(TEMPLATES.iterdir()):
        text = path.read_text(encoding="utf-8")
        if path.name == build.KIT_JS:
            text = _strip_icon_map(text)
        if path.suffix != ".css":  # comments are prose; lines kept for the numbers
            text = re.sub(r"/\*.*?\*/|<!--.*?-->", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
        for n, line in enumerate(text.splitlines(), 1):
            code = re.sub(r"(?<![:\\])//.*$", "", line) if path.suffix != ".css" else line
            for rx, what in ((quoted, "a quoted network id"), (keyed, "a network-keyed map"),
                             (prop, "a network property")):
                if path.suffix in (".js", ".html") and rx.search(code):
                    found.append(f"{path.name}:{n} {what}: {line.strip()[:90]}")
            tiles = {m for m in css_tile.findall(line) if m in ids}
            if tiles and path.name != build.BASE_CSS:
                found.append(f"{path.name}:{n} a network tile style outside _base.css")
    return found


def test_no_network_list_in_the_card_templates():
    offenders = _template_offenders()
    assert not offenders, (
        "A card names a network outside its icon (_kit.js NET_ICONS, _base.css "
        ".pk-net-<id>): read NETWORKS (the registry, written in by build.py):\n"
        + "\n".join(offenders)
    )


def test_the_scan_catches_a_reintroduced_list(tmp_path):
    """The scanner itself: a fixed map and a fixed tuple are found."""
    (tmp_path / "bad.py").write_text('NAMES = {"x": "X"}\nPLATFORMS = ("threads", "bluesky")\n')
    offenders = _python_offenders(tmp_path)
    assert any("map keyed" in o for o in offenders) and any("collection" in o for o in offenders)


# --------------------------------------------------------------------------- #
# (b) one icon per network in the kit
# --------------------------------------------------------------------------- #
def _icon_ids() -> set[str]:
    js = (TEMPLATES / build.KIT_JS).read_text(encoding="utf-8")
    start = js.index("var NET_ICONS = {")
    block = js[start:js.index("\n  };", start)]
    return set(re.findall(r"^    ([a-z_]+): \[", block, re.M))


def test_every_network_has_its_icon_tile_and_colour():
    for platform in sorted(set(registry.PROVIDERS) | set(WRITING_ONLY_LIMITS)):
        assert platform in _icon_ids(), f"_kit.js NET_ICONS has no icon for {platform}"
        css = (TEMPLATES / build.BASE_CSS).read_text(encoding="utf-8")
        rule = re.search(rf"[^}}]*\.pk-net-{platform}\b[^{{]*\{{([^}}]*)\}}", css)
        assert rule, f"_base.css has no .pk-net-{platform} tile"
        tokens = set(build.NETWORK_COLOURS) | set(build.NETWORK_MONO["light"])
        for token in re.findall(r"var\(--(net-[\w-]+)\)", rule.group(1)):
            assert token in tokens, f".pk-net-{platform} reads --{token}, which build.py never writes"


# --------------------------------------------------------------------------- #
# (c) a made-up network flows through
# --------------------------------------------------------------------------- #
class _Settings(NetworkSettings):
    pass


class _Mastodon(NetworkProvider):
    """A network no code knows: no threads, no first comment, no icon."""

    platform = "mastodon_test"
    label = "Mastodon Test"
    order = 50
    text = TextRules(counting="code_points", limit=500)
    media = MediaRules(max_items_per_part=4, max_images=4, max_videos=1, max_gifs=0,
                       mix_images_and_video=False)
    capabilities = Capabilities()
    settings_model = _Settings
    web_hosts = frozenset({"mastodon.example"})


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setitem(registry.PROVIDERS, _Mastodon.platform, _Mastodon())
    return _Mastodon.platform


def test_a_new_entry_reaches_every_derived_list_and_text(fake):
    assert fake in networks.publish_platforms() and fake in networks.platform_choices()
    assert fake in networks.card_platforms() and fake in networks.unread_platforms()
    assert "Mastodon Test" in networks.fill("to its {publish_networks} account")
    assert "no network" not in networks.fill("{unread_networks}")
    assert "Mastodon Test: up to 4 images or 1 video per post." in networks.fill("{media_rules}")
    # A network with one text kind of post is no media-only one; Instagram's every kind needs media.
    assert fake not in networks.media_only_platforms() and "instagram" in networks.media_only_platforms()
    assert "mastodon.example" in networks.post_hosts()
    assert networks.platform_of_host("mastodon.example") == fake
    assert networks.kit_data()[fake]["name"] == "Mastodon Test"


def test_a_new_entry_reaches_the_cards_with_the_fallback_icon(fake):
    html = build.render("post_cards.html")
    assert '"mastodon_test": {"name": "Mastodon Test"' in html  # the kit's NETWORKS
    assert '"mastodon.example": 1' in html  # the bridge's POST_HOSTS
    assert fake not in _icon_ids()  # so netIcon draws its initial (pk-net-letter)
    assert "pk-net-letter" in html


def test_a_new_entry_reaches_the_payloads_and_labels(fake):
    from app.mcp.default_account import label_for
    from app.mcp.tools_accounts import _limits
    from app.mcp.widgets import payload_faces, payloads_calendar, payloads_post_cards

    assert payload_faces.acting({"acting_as": {"postory": "a@b.c", fake: "kiln"}}) == (fake, "kiln")
    assert payloads_post_cards._account({"platform": fake, "handle": "kiln@social.example"}) == {
        "platform": fake, "handle": "kiln@social.example",
    }
    assert payloads_calendar._account(fake, "kiln") == {"platform": fake, "handle": "kiln"}
    assert label_for(fake, "kiln") == "@kiln · Mastodon Test"
    limits = _limits(SimpleNamespace(platform=fake))
    assert limits["text_max"] == 500 and limits["max_parts"] == 1 and "multi_part" not in limits


def test_a_capability_the_entry_lacks_is_refused_with_its_reason(fake):
    from app.mcp.draft_extras import check_first_comment
    from app.mcp.drafts_ops import topic_tag_for
    from app.services.post_delivery_validation import _threads_parts
    from app.services.threads_util import multipart_refusal

    target = SimpleNamespace(id=uuid.uuid4(), platform=fake)
    with pytest.raises(HTTPException) as refused:
        check_first_comment([target], "Hi")
    # A network does nothing it did not turn on: the registry's refusal.
    assert refused.value.detail == "Mastodon Test doesn't allow a first comment"
    assert refused.value.fields["capability_state"] == "unsupported"
    with pytest.raises(McpFailure) as refused:
        topic_tag_for(target, "news")
    assert "(Mastodon Test: unsupported)" in str(refused.value)
    assert not _threads_parts(fake) and multipart_refusal(fake) == "Mastodon Test does not support multipart posts"


def test_linkedin_reads_its_entry():
    """The real second case: a name for a handle, one post,
    no first comment, its own hosts and picture CDN."""
    from app.mcp.default_account import label_for
    from app.mcp.draft_extras import check_first_comment

    assert label_for("linkedin", "Kiln Studio") == "Kiln Studio · LinkedIn"
    assert networks.display_handle("linkedin", "Kiln Studio") == "Kiln Studio"
    assert not networks.can_thread("linkedin") and networks.platform_of_host("www.linkedin.com") == "linkedin"
    assert "https://media.licdn.com" in build.resource_domains()
    with pytest.raises(HTTPException, match="LinkedIn doesn't allow a first comment"):
        check_first_comment([SimpleNamespace(id=uuid.uuid4(), platform="linkedin")], "Hi")


# --------------------------------------------------------------------------- #
# (a, prose) no hand-written list of networks in what a client reads
# --------------------------------------------------------------------------- #
_CAPS = tuple(Capabilities.__dataclass_fields__)


def _registry_lists() -> set[str]:
    """Every list of network names the registry itself writes (lower case)."""
    sets = [networks.publish_platforms(), networks.archive_platforms(), networks.free_platforms(),
            networks.unread_platforms(), networks.viewless_platforms(), networks.media_only_platforms(),
            *(networks.networks_with(c) for c in _CAPS)]
    out = {networks.names(s, conj).lower() for s in sets for conj in ("or", "and") if len(s) > 1}
    return out | {networks.fill("{publish_ids}").lower(), networks.fill("{platform_choices}").lower()}


def _list_spans(text: str) -> list[str]:
    """Each "A, B and C" / "A or B" / "A/B" run of network names or ids in ``text``."""
    words = sorted({w for p in registry.PROVIDERS.values() for w in (p.platform, p.label, p.network_name)}
                   | {n.title() for n in WRITING_ONLY_LIMITS}, key=len, reverse=True)
    one = "(?:" + "|".join(re.escape(w) for w in words) + ")"
    span = re.compile(rf"(?<![\w@./-]){one}(?:(?:/|, |,? (?:and|or) ){one})+(?![\w-])", re.I)
    return [m.group(0) for m in span.finditer(text)]


def _hand_written(texts: dict[str, str], allowed: frozenset = frozenset()) -> list[str]:
    """The lists in ``texts`` that are not (part of) one in ``allowed`` (lower case)."""
    return [f"{where}: {span!r}" for where, text in texts.items()
            for span in _list_spans(" ".join(text.split())) if not any(span.lower() in a for a in allowed)]


async def _served_texts() -> dict[str, str]:
    """tools/list (descriptions, titles, parameter texts), the prompts and the
    server instructions, as a client gets them."""
    from app.mcp import prompts
    from app.mcp.server import MCP_INSTRUCTIONS, mcp

    out = {"instructions": MCP_INSTRUCTIONS}
    for tool in await mcp.list_tools():
        wire = tool.to_mcp_tool() if hasattr(tool, "to_mcp_tool") else tool
        out[f"tool {tool.name}"] = json.dumps(wire.model_dump(mode="json", exclude_none=True, by_alias=True))
    for name, (fn, title, description) in prompts.PROMPTS.items():
        out[f"prompt {name}"] = f"{title}. {description}"
    out["prompt texts"] = " ".join((prompts.render_reply_inbox(), prompts.render_plan_week(),
                                    prompts.render_daily_brief()))
    return out


def _route_texts() -> dict[str, str]:
    from app.api.routes.v1 import public_openapi
    from app.main import app

    return {"openapi v1": json.dumps(public_openapi(app))}


async def test_no_hand_written_network_list_in_served_text():
    """After the tokens are filled, every list is one the registry wrote."""
    offenders = _hand_written({**await _served_texts(), **_route_texts()}, frozenset(_registry_lists()))
    assert not offenders, (
        "A list of networks written by hand: use a registry token ({publish_networks}, "
        "{networks_with:<capability>} …, app/mcp/networks.py):\n" + "\n".join(offenders))


#: Strings that list networks for a reason no registry field holds: the
#: archive's post-id grammar (one parser per archive network, like
#: ``received_ops._platform_gaps``), quoted in its refusal.
PROSE_ALLOWLIST = {("common.py", "parse_tweet_id"), ("post_refs.py", "_SHAPES")}


def _is_docstring(node, parent) -> bool:
    return (isinstance(parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and parent.body and isinstance(parent.body[0], ast.Expr) and parent.body[0].value is node)


def _tool_function(parent) -> bool:
    return isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
        "mcp_tool" in ast.unparse(d) for d in parent.decorator_list)


def test_no_hand_written_network_list_in_mcp_source():
    """The source the texts are made of: every string literal a model or a
    user can read — messages, hints, tool docstrings (a description before its
    tokens are filled). Other docstrings are notes for the reader of the code."""
    texts = {}
    for path in sorted(MCP.rglob("*.py")):
        rel = path.relative_to(MCP).as_posix()
        if rel.startswith(SKIP_DIRS) or rel == "networks.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            parent = parents.get(parents.get(node))
            if _is_docstring(node, parent) and not _tool_function(parent):
                continue
            scope, up = None, node
            while up in parents and scope is None:
                up = parents[up]
                if isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    scope = up.name
                elif isinstance(up, ast.Assign):
                    scope = next((t.id for t in up.targets if isinstance(t, ast.Name)), None)
            if (path.name, scope) not in PROSE_ALLOWLIST:
                texts[f"{rel}:{node.lineno}"] = node.value
    offenders = _hand_written(texts)
    assert not offenders, "A network list written by hand in app/mcp:\n" + "\n".join(offenders)


def test_the_prose_scan_catches_a_list():
    assert _hand_written({"t": "Draft posts on X, Threads or Bluesky."})
    assert _hand_written({"t": "`platform` x, threads or bluesky"})
    assert _hand_written({"t": "20 min Threads/Bluesky, 1 h X"})
    assert not _hand_written({"t": f"Draft posts on {networks.names(networks.publish_platforms())}."},
                             frozenset(_registry_lists()))


#: ``{word}`` in a served text that is a shape, not a token: a REST path's
#: parameter, filled by the caller. (``{a, b}`` is an object's shape: skipped.)
SHAPES = {"post_id", "media_id", "run_id", "connection_id", "id", "scheduled_post_id", "network", "platform",
          "generation_id", "task_id", "webhook_id", "skill", "field", "asset_id", "folder", "feed_id",
          "label", "item", "slug", "set",
          "kind"}  # slug: GET /api/v1/tool-connectors/link/{slug}; kind: POST /api/v1/me/renewals/{kind}


async def test_no_unfilled_token_in_served_text():
    texts = {**await _served_texts(), **_route_texts()}
    left = sorted({f"{where}: {{{m}}}" for where, text in texts.items()
                   for m in re.findall(r"\{([a-z_]+(?::\w+)?)\}", text) if m not in SHAPES})
    assert not left, "A placeholder no one filled:\n" + "\n".join(left)


def test_no_network_name_list_or_host_rule_in_the_card_templates():
    """The cards read names and hosts from NETWORKS / POST_HOSTS: no array of
    labels, no hostname rule of a network."""
    labels = {p.network_name for p in registry.PROVIDERS.values()} | {n.title() for n in WRITING_ONLY_LIMITS}
    hosts = {h for p in registry.PROVIDERS.values() for h in p.web_hosts}
    found = []
    for path in sorted(TEMPLATES.iterdir()):
        if path.suffix not in (".js", ".html"):
            continue
        code = re.sub(r"/\*.*?\*/|<!--.*?-->", "", path.read_text(encoding="utf-8"), flags=re.S)
        code = re.sub(r"(?<![:\\])//.*", "", code)
        if path.name == build.KIT_JS:
            code = _strip_icon_map(code)
        quoted = set(re.findall(r"""["']([^"'\n]{1,40})["']""", code))
        found += [f"{path.name}: label {q!r}" for q in quoted & labels]
        # Whole host names only: Telegram's "t.me" is inside any "event.message".
        found += [f"{path.name}: host {h!r}" for h in hosts
                  if re.search(r"(?<![\w.-])" + re.escape(h).replace(r"\.", r"\\?\.") + r"(?![\w-])", code)]
    assert not found, "\n".join(found)


def test_a_one_part_network_is_never_told_to_use_another_part():
    """LinkedIn takes one part: its too-many-media refusal frees the post's
    media; a network with parts keeps "or attach to another part"."""
    from app.services.posts.media_url_rules import _check_x_rule

    image = SimpleNamespace(media_type="image", mime_type="image/png")
    with pytest.raises(McpFailure) as one:
        _check_x_rule([image] * 21, "", 1, platform="linkedin")
    assert one.value.fields["hint_id"] == "media_free_only_part" and "another part" not in one.value.fields["hint"]
    with pytest.raises(McpFailure) as many:
        _check_x_rule([image] * 21, "", 1, platform="x")
    assert many.value.fields["hint_id"] == "media_free_part"


async def test_a_client_without_cards_is_sent_to_the_drafts_page(monkeypatch):
    """attach_media_from_chat's awaiting_upload never says "the card above" to
    a client that draws no card (card_host's verdict)."""
    from app.mcp import card_host, media_chat_ops, tools_media_chat

    body = {"status": "awaiting_upload", "upload_card": True, "message": "… in the card above …"}
    monkeypatch.setattr(media_chat_ops, "attach_chat_files", lambda *a, **k: dict(body))
    monkeypatch.setattr(tools_media_chat, "_spend", lambda *a: None)
    monkeypatch.setattr(tools_media_chat, "resolve_caller", lambda: SimpleNamespace(user_id=uuid.uuid4()))

    async def verdict(value):
        return value

    fn = getattr(tools_media_chat.attach_media_from_chat, "__wrapped__", tools_media_chat.attach_media_from_chat)
    post = str(uuid.uuid4())
    monkeypatch.setattr(card_host, "tool_client_renders_cards", lambda: verdict(False))
    assert (await fn(post_id=post, part=1))["message"] == media_chat_ops.SAY_NO_CARD
    assert "card" not in media_chat_ops.SAY_NO_CARD
    monkeypatch.setattr(card_host, "tool_client_renders_cards", lambda: verdict(None))
    assert (await fn(post_id=post, part=1))["message"] == body["message"]

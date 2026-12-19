"""Linear-time HTML extraction for the link tools and the link-preview route.

Every extractor here used to be a regex of the shape
``<meta[^>]+property=...[^>]+content=["\']([^"\']+)["\']`` or ``<[^>]+>``. Against
a document containing no ``>`` those backtrack from every ``<`` start position —
quadratic, measured at 109 s on a 200 KB body of ``"<meta " * N``, on a
*synchronous* call inside an async route. Four such requests took the API down.

libxml2 (via lxml, already a dependency) parses in linear time and cannot be made
to backtrack, so the fix is not a better regex — it is not using one. Parsing is
still CPU work, so async callers must run these through
``anyio.to_thread.run_sync``: bounded work on the loop is still work on the loop.

Nothing here raises. A hostile or malformed document yields "no match", which is
what every caller already handles.
"""

import re

from lxml import etree

# Hard ceiling on what we hand libxml2. Linear-time parsing still allocates a
# tree, and a caller that forgot to bound its download should not be able to turn
# a 500 MB page into 500 MB of DOM.
MAX_PARSE_BYTES = 4_000_000

_ATTR_KEYS = ("property", "name", "itemprop")


def parse_document(markup: str | bytes | None):
    """Parse *markup* into an lxml element tree, or return None.

    A fresh parser per call on purpose: lxml parser objects are not safe to share
    across threads, and these run in a threadpool.
    """
    if not markup:
        return None
    if isinstance(markup, bytes):
        markup = markup.decode("utf-8", errors="replace")
    if len(markup) > MAX_PARSE_BYTES:
        markup = markup[:MAX_PARSE_BYTES]
    try:
        return etree.fromstring(markup, parser=etree.HTMLParser(recover=True))
    except Exception:
        return None


def meta_index(doc) -> dict[tuple[str, str], str]:
    """One pass over every ``<meta>``: ``{(attr, lowercased key): content}``.

    First occurrence wins, which is what a left-to-right regex search did.
    """
    index: dict[tuple[str, str], str] = {}
    if doc is None:
        return index
    for el in doc.iter("meta"):
        content = (el.get("content") or "").strip()
        if not content:
            continue
        for attr in _ATTR_KEYS:
            key = el.get(attr)
            if key:
                index.setdefault((attr, key.strip().lower()), content)
    return index


def og(index: dict[tuple[str, str], str], prop: str) -> str | None:
    """``og:<prop>``, accepting both ``property=`` and the ``name=`` misspelling."""
    key = f"og:{prop}".lower()
    return index.get(("property", key)) or index.get(("name", key))


def named(index: dict[tuple[str, str], str], name: str) -> str | None:
    """``name="<name>"`` or ``name="twitter:<name>"``, in that order."""
    key = name.lower()
    return (
        index.get(("name", key))
        or index.get(("name", f"twitter:{key}"))
        or index.get(("property", f"twitter:{key}"))
    )


def document_title(doc) -> str | None:
    if doc is None:
        return None
    node = doc.find(".//title")
    if node is None:
        return None
    text = (node.text or "").strip()
    return text or None


def element_text(el) -> str:
    """Plain text of a subtree, with ``<br>`` as a newline.

    Replaces ``re.sub(r"<[^>]+>", "", fragment)``, which was both the quadratic
    one and wrong (it stripped ``<`` in prose and kept markup with a ``>`` inside
    an attribute).
    """
    if el is None:
        return ""
    parts: list[str] = []

    def walk(node, include_tail: bool) -> None:
        tag = node.tag
        if isinstance(tag, str):
            if tag.lower() == "br":
                parts.append("\n")
            else:
                if node.text:
                    parts.append(node.text)
                for child in node:
                    walk(child, True)
        if include_tail and node.tail:
            parts.append(node.tail)

    walk(el, False)
    return re.sub(r"\n{3,}", "\n\n", "".join(parts)).strip()


def collapsed_text(el) -> str:
    """:func:`element_text` with all whitespace collapsed to single spaces."""
    return re.sub(r"\s+", " ", element_text(el)).strip()


# Page chrome around an article, never its text (page_reader's plain-HTTP read).
# A consent or cookie dialog goes by its role (dialog / alertdialog) or
# aria-modal, never by the words in it.
_CHROME_TAGS = frozenset({
    "script", "style", "noscript", "template", "svg", "iframe", "nav", "footer",
    "header", "aside", "form", "button", "dialog", "select",
})
_DIALOG_ROLES = frozenset({"dialog", "alertdialog"})
_HEADINGS = {f"h{n}": "#" * n for n in range(1, 7)}
_BLOCKS = frozenset({*_HEADINGS, "p", "li", "pre", "blockquote", "td", "dd", "dt", "figcaption"})


def _tag(el) -> str:
    return el.tag.lower() if isinstance(el.tag, str) else ""


def _is_chrome(el) -> bool:
    return (
        _tag(el) in _CHROME_TAGS
        or (el.get("role") or "").strip().lower() in _DIALOG_ROLES
        or (el.get("aria-modal") or "").strip().lower() == "true"
    )


def _drop(el) -> None:
    """Remove ``el`` and its subtree, keeping the text that follows it (its tail)."""
    parent = el.getparent()
    if parent is None:
        return
    if el.tail:
        prev = el.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or "") + el.tail
        else:
            parent.text = (parent.text or "") + el.tail
    parent.remove(el)


def _content_root(doc):
    """The page's one top-level ``<article>``; else ``<main>`` / ``role=main`` (a section
    page of many article teasers too); else ``<body>``."""
    articles = [el for el in doc.iter("article") if not any(_tag(a) == "article" for a in el.iterancestors())]
    if len(articles) == 1:
        return articles[0]
    for path in (".//main", ".//*[@role='main']", ".//body"):
        node = doc.find(path)
        if node is not None:
            return node
    return doc


def page_text(doc) -> str:
    """A page's readable text: its article (else main, else body) without page chrome,
    one block per heading (``#``), paragraph, list item (``-``) or code block (fenced,
    kept whole). The collapsed text of that root when it has no such blocks; '' for
    nothing. Changes ``doc`` (the chrome is removed from it)."""
    if doc is None:
        return ""
    for el in [el for el in doc.iter() if _tag(el) and _is_chrome(el)]:
        _drop(el)
    root = _content_root(doc)
    blocks: list[str] = []
    for el in root.iter():
        tag = _tag(el)
        if tag not in _BLOCKS or any(_tag(a) in _BLOCKS for a in el.iterancestors()):
            continue
        if tag == "pre":
            code = element_text(el)
            if code:
                blocks.append(f"```\n{code}\n```")
            continue
        text = collapsed_text(el)
        if not text:
            continue
        if tag in _HEADINGS:
            text = f"{_HEADINGS[tag]} {text}"
        elif tag == "li":
            text = f"- {text}"
        blocks.append(text)
    return "\n\n".join(blocks) if blocks else collapsed_text(root)

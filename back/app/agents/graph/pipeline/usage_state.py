"""Enrichment capture helpers for the AI run flow.

The ADK run shares a ``state`` dict that is read back after the run via
``post_session.state``. Tools mark which external APIs a request touched here so
the runner can surface ``enriched`` / ``external_apis`` metadata afterwards. This
is metadata only — a request is still exactly ONE generation regardless of how
many external sources it pulled in.

Kept dependency-free and None-safe so it can be called from any node/tool that
holds the run state.
"""

from typing import Any, Optional

# Map link-extraction ``source_type`` values (from
# ``extract_link_content_impl``) to coarse enrichment markers. Anything web-ish
# that isn't an explicit social/video source falls back to "web_page".
_SOURCE_TYPE_MARKERS = {
    "youtube_video": "youtube",
    "twitter": "social_link",
    "threads": "social_link",
    "linkedin": "social_link",
    "article": "web_page",
}


def add_external_api(state: Optional[Any], name: str) -> None:
    """Record that ``name`` external API was used during this run.

    Reads ``state["external_apis"]`` (a list), appends ``name`` if not already
    present, and writes it back. Safe when ``state`` is None.
    """
    if state is None or not name:
        return
    existing = state.get("external_apis")
    apis = list(existing) if isinstance(existing, list) else []
    if name not in apis:
        apis.append(name)
    state["external_apis"] = apis


def mark_noop(state: Optional[Any]) -> None:
    """Flag this run as a no-op — it did no real work, only informed the user of
    a problem (no connected account, no model, unparseable request, link failed,
    all writers failed, …). The runner surfaces this as ``billable=False`` so the
    request is recorded but does NOT consume the user's generation quota.

    Safe when ``state`` is None. A turn whose text change came first (``EDIT_DONE_KEY``,
    ``edit_first``) did real work: the save or schedule after it never unbills it.
    """
    if state is None or state.get(EDIT_DONE_KEY):
        return
    state["_noop"] = True


#: This turn's edit came first and changed a post (``pipeline/edit_first.py``).
EDIT_DONE_KEY = "_turn_edit_done"


def marker_for_source_type(source_type: Optional[str]) -> str:
    """Coarse enrichment marker for a link-extraction ``source_type``.

    Unknown / web-ish types fall back to "web_page".
    """
    return _SOURCE_TYPE_MARKERS.get(source_type or "", "web_page")

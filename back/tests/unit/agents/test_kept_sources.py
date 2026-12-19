"""The sources a chat keeps (``pipeline/kept_sources``): read once, charged once."""

from __future__ import annotations

from types import SimpleNamespace

from app.agents.graph.pipeline import context as link_context, kept_sources
from app.agents.graph.pipeline.link_prefetch import start_link_prefetch
from app.agents.tools.link_tools.extract import ARTICLE_READER_VERSION, PARSED_META_KEY
from tests.factories.link_fixtures import credits_cover_every_act, video_length  # noqa: F401  (fixture imports)

A, B = "https://blog.test/a", "https://blog.test/b"


def _reader(monkeypatch, calls: list):
    async def read(url, state):
        calls.append(url)
        state.update({"_parsed_url": url, "_parsed_content": f"text of {url} " * 20, PARSED_META_KEY: {
            "v": ARTICLE_READER_VERSION, "source_type": "article"}})
        return {"success": True, "source_type": "article", "cleaned_length": 400}

    monkeypatch.setattr(link_context, "extract_link_content_impl", read)


async def _turn(state: dict, url: str) -> dict:
    state["_turn_charges"] = {}
    assert await link_context.read_turn_link(SimpleNamespace(state=state, invocation_id="i"), url) is None
    assert state["_parsed_url"] == url and url in state["_parsed_content"]
    return state["_turn_charges"]


async def test_a_page_the_chat_comes_back_to_is_read_and_charged_once(monkeypatch):
    calls: list[str] = []
    _reader(monkeypatch, calls)
    state: dict = {}
    assert [len(await _turn(state, url)) for url in (A, B, A, B, A)] == [1, 1, 0, 0, 0]
    assert calls == [A, B]
    state["_turn_message"] = f"a post from {A}"
    start_link_prefetch(SimpleNamespace(state=state, invocation_id="i"))
    assert calls == [A, B]  # the prefetch consults the same list


async def test_a_source_past_the_last_five_is_read_and_charged_again(monkeypatch):
    calls: list[str] = []
    _reader(monkeypatch, calls)
    state: dict = {}
    for n in range(6):
        await _turn(state, f"https://blog.test/{n}")
    assert len(state[kept_sources.KEPT_SOURCES_KEY]) == kept_sources.MAX_KEPT
    assert await _turn(state, "https://blog.test/5") == {}
    assert len(await _turn(state, "https://blog.test/0")) == 1


async def test_the_source_of_a_chat_from_before_the_list_is_kept_when_another_is_read(monkeypatch):
    calls: list[str] = []
    _reader(monkeypatch, calls)
    state = {"_parsed_url": A, "_parsed_content": f"text of {A} " * 20,
             PARSED_META_KEY: {"v": ARTICLE_READER_VERSION, "source_type": "article"}}
    await _turn(state, B)
    assert await _turn(state, A) == {} and calls == [B]


def test_a_video_is_the_same_source_under_any_of_its_links():
    key = kept_sources.source_key("https://youtu.be/dQw4w9WgXcQ?t=3")
    assert key == kept_sources.source_key("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

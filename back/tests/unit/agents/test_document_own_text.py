"""The user's own text in a chat document (a YouTube description in a file) is their text — a create
copies it as source my_text (its anchors found in the document), never a topic the writer rewrites and translates."""

import asyncio

from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.validate import check_create, exact_copies
from app.services.chat_attachments import doc_registry

DESCRIPTION = ("Platforms are cutting reach for generic posts with nothing of yours in them. Here's how the "
               "algorithm changed, what now backfires, and how to get more reach with your own experience.")


def _state():
    return {doc_registry.DOCUMENTS_KEY: [{"n": 1, "id": "d1", "name": "description.txt", "chars": len(DESCRIPTION)}],
            "_turn_meta": {"documents": ["d1"]}, "posts": [],
            "_turn_message": "Make a YouTube post with this video, the description is in the file."}


def _create(**extra):
    return CreateAction(kind="create", brief="The user's description", source="my_text",
                        my_text_start="Platforms are cutting reach for generic posts",
                        my_text_end="more reach with your own experience.", **extra)


def _codes(action, documents):
    return [(e["field"], e["code"]) for e in check_create(_state(), 1, action, [], documents)]


def test_anchors_found_in_the_sent_document_pass():
    assert ("my_text_start", "text_not_found") not in _codes(_create(), {1: DESCRIPTION})
    assert ("my_text_start", "text_not_found") not in _codes(_create(documents=[1]), {1: DESCRIPTION})


def test_anchors_in_no_text_of_theirs_are_refused():
    assert ("my_text_start", "text_not_found") in _codes(_create(), None)
    assert ("my_text_start", "text_not_found") in _codes(_create(), {1: "Another text altogether."})


def test_a_topic_create_never_reads_the_document_as_its_text():
    topic = CreateAction(kind="create", brief="A post", source="topic", my_text="Platforms are cutting reach")
    assert ("my_text", "text_not_found") not in _codes(topic, {1: DESCRIPTION})


def test_a_short_copy_is_stored_as_the_documents_own_characters():
    action = CreateAction(kind="create", brief="x", source="my_text", keep_wording=True,
                          my_text="here's how the algorithm changed")
    kept = exact_copies(_state(), [action], [], {1: DESCRIPTION})
    assert kept[0]["my_text"] == "Here's how the algorithm changed"


def test_own_text_documents_loads_only_own_text_creates(monkeypatch):
    from app.agents.graph.pipeline import chat_documents

    asked = []

    async def load(state, numbers):
        asked.append(numbers)
        return {n: DESCRIPTION for n in numbers}

    monkeypatch.setattr(doc_registry, "load_texts", load)
    topic = CreateAction(kind="create", brief="A post", source="topic")
    assert asyncio.run(chat_documents.own_text_documents(_state(), [topic])) == {}
    assert asyncio.run(chat_documents.own_text_documents(_state(), [topic, _create()])) == {1: DESCRIPTION}
    assert asked == [[1]]


def test_dispatch_reads_the_create_documents_only_for_own_text(monkeypatch):
    from types import SimpleNamespace

    from app.agents.graph.pipeline import dispatch

    async def load(state, numbers):
        return {n: DESCRIPTION for n in numbers}

    monkeypatch.setattr(doc_registry, "load_texts", load)
    assert asyncio.run(dispatch._own_documents(_state(), SimpleNamespace(sub_mode="FROM_TEXT"))) == [DESCRIPTION]
    assert asyncio.run(dispatch._own_documents(_state(), SimpleNamespace(sub_mode="CREATE"))) == []


def test_a_kept_copy_of_the_document_is_checked_as_their_words():
    from app.agents.graph.pipeline.kept_words import checks_kept_words
    from app.agents.graph.pipeline.schemas import PostPlan

    plan = PostPlan(sub_mode="FROM_TEXT", brief="x", source_text=DESCRIPTION, keep_wording=True)
    assert not checks_kept_words(_state(), plan, [])
    assert checks_kept_words(_state(), plan, [DESCRIPTION])

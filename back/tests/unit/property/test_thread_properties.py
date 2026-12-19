"""Property-based tests for thread (multi-part post) helpers.

Targets
-------
- ``app.services.threads_util.get_thread_parts`` / ``get_thread_parts_media``
  (P17): part ordering, length, and per-part media disjointness.
- ``app.agents.tools.post_core.apply_thread_edit_core`` and its structural
  wrappers (P18): reorder is a permutation, remove drops exactly one, append
  grows by exactly one, and a rejected edit never touches ``archived_posts``.

Everything is pure/DB-free: the ``get_thread_parts_media`` DB collaborator is a
faithful in-memory fake that applies the same column filters the real query
does (so a dropped ``segment_id`` / ``status`` / ``post_id`` filter in the
target would surface as leaked or duplicated media), and the ``apply_thread_edit_core``
state is a plain dict with no ``_session_id`` / ``db_post_id`` so no in-progress
store or shadow-sync collaborator is reached. The shared strategies in
``tests/support/strategies.py`` (calendar/kb/handles/wallet) don't model threads,
so this file defines its own small local composites.
"""

from __future__ import annotations

import copy
import uuid
from collections import Counter

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.agents.tools.post_core import (
    apply_thread_edit_core,
    current_parts,
    thread_add_part_core,
    thread_remove_part_core,
    thread_reorder_parts_core,
)
from app.services.threads_util import get_thread_parts, get_thread_parts_media

pytestmark = pytest.mark.property


# --------------------------------------------------------------------------- #
# Minimal in-memory models (stand in for ORM Post / Segment / PostMedia rows).
# --------------------------------------------------------------------------- #
class _Segment:
    def __init__(self, seg_id, content: str, position: int):
        self.id = seg_id
        self.content = content
        self.position = position


class _Post:
    def __init__(self, post_id, content: str, segments):
        self.id = post_id
        self.content = content
        self.segments = segments


class _Media:
    def __init__(self, media_id, post_id, segment_id, status: str, position: int):
        self.id = media_id
        self.post_id = post_id
        self.segment_id = segment_id
        self.status = status
        self.position = position


class _FakeQuery:
    """Applies the real query's column filters against in-memory rows.

    Each clause the target passes is a SQLAlchemy binary expression whose
    ``.left.key`` is the column name and whose ``.right`` carries the compared
    value (``None`` for ``IS NULL``). Matching every clause row-by-row makes the
    fake behave exactly like the DB, so dropping any filter in the target
    changes the result set.
    """

    def __init__(self, rows):
        self._rows = rows
        self._clauses = []

    def filter(self, *clauses):
        self._clauses.extend(clauses)
        return self

    def order_by(self, *args):
        return self

    def _match(self, row) -> bool:
        for clause in self._clauses:
            key = clause.left.key
            val = getattr(clause.right, "value", None)
            if getattr(row, key, None) != val:
                return False
        return True

    def all(self):
        matched = [r for r in self._rows if self._match(r)]
        matched.sort(key=lambda r: r.position)
        return [(r.id,) for r in matched]


class _FakeDB:
    def __init__(self, rows):
        self._rows = rows

    def query(self, *args):
        return _FakeQuery(self._rows)


# --------------------------------------------------------------------------- #
# Local strategies.
# --------------------------------------------------------------------------- #
_text = st.text(max_size=40)
# Part strings with no leading/trailing whitespace and non-empty after strip,
# so apply_thread_edit_core's `p.rstrip()` / `p.strip()` cleaning is a no-op and
# the multiset comparisons are exact.
_part = st.text(
    alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd")),
    min_size=1,
    max_size=20,
)


@st.composite
def _post_with_segments(draw):
    """A _Post plus the (position, content) segment tuples, in sorted order.

    Segments are handed to the Post in a random permutation so ordering is
    actually exercised; positions are unique to give a total order.
    """
    content = draw(_text)
    segs = draw(
        st.lists(
            st.tuples(st.integers(-50, 50), _text),
            max_size=6,
            unique_by=lambda t: t[0],
        )
    )
    objs = [_Segment(uuid.uuid4(), c, pos) for pos, c in segs]
    shuffled = draw(st.permutations(objs))
    post = _Post(uuid.uuid4(), content, list(shuffled))
    ordered = sorted(segs, key=lambda t: t[0])
    return post, content, ordered


@st.composite
def _thread_with_media(draw):
    """A _Post with segments and a media table full of rows that must be
    filtered: wrong post, non-uploaded status, and orphan segment ids that the
    target must exclude."""
    n = draw(st.integers(0, 4))
    segments = [_Segment(uuid.uuid4(), draw(_text), i) for i in range(n)]
    post = _Post(uuid.uuid4(), draw(_text), segments)
    seg_ids = [s.id for s in segments]

    # Buckets a media row may legitimately or illegitimately point at.
    other_post = uuid.uuid4()
    orphan_seg = uuid.uuid4()
    seg_choices = [None, orphan_seg] + seg_ids
    post_choices = [post.id, other_post]

    n_media = draw(st.integers(0, 8))
    media = []
    for _ in range(n_media):
        media.append(
            _Media(
                media_id=uuid.uuid4(),
                post_id=draw(st.sampled_from(post_choices)),
                segment_id=draw(st.sampled_from(seg_choices)),
                status=draw(st.sampled_from(["uploaded", "pending", "expired"])),
                position=draw(st.integers(0, 100)),
            )
        )
    return post, segments, seg_ids, media


def _make_state(parts, platform=None, archived=None):
    is_thread = len(parts) > 1
    post = {
        "id": "post-1",
        "post": parts[0],
        "parts": list(parts) if is_thread else None,
        "is_thread": is_thread,
        "created_at": "2020-01-01T00:00:00+00:00",
        "updated_at": "2020-01-01T00:00:00+00:00",
        "model": "model-x",
    }
    state = {"posts": [post], "archived_posts": list(archived or [])}
    if platform is not None:
        state["social_connection_platform"] = platform
    return state


def _read_parts(state):
    return current_parts(state["posts"][0])


# --------------------------------------------------------------------------- #
# P17 — get_thread_parts / get_thread_parts_media.
# --------------------------------------------------------------------------- #
@given(_post_with_segments())
def test_get_thread_parts_length_and_order(data):
    post, content, ordered = data
    parts = get_thread_parts(post)

    # Length is exactly 1 (content) + number of segments.
    assert len(parts) == 1 + len(post.segments)
    # Part 1 is always the post content.
    assert parts[0] == content
    # Remaining parts follow segment position order, regardless of input order.
    assert parts[1:] == [c for _, c in ordered]


@given(_thread_with_media())
def test_get_thread_parts_media(data):
    post, segments, seg_ids, media = data
    db = _FakeDB(media)

    result = get_thread_parts_media(db, post)

    # One entry per part: content + each segment.
    assert len(result) == 1 + len(segments)
    # Contents line up with the ordered parts.
    assert result[0][0] == post.content
    for (content, _ids), seg in zip(result[1:], segments):
        assert content == seg.content

    flat = [mid for _content, ids in result for mid in ids]
    # Every media id appears at most once across all parts.
    assert len(flat) == len(set(flat))

    # The returned set is exactly the uploaded rows of THIS post assigned to a
    # part that exists (segment_id NULL or a real segment). This is what falls
    # apart if the target drops the status / post_id / segment_id filter.
    valid = frozenset(seg_ids)
    expected = {
        m.id
        for m in media
        if m.status == "uploaded"
        and m.post_id == post.id
        and (m.segment_id is None or m.segment_id in valid)
    }
    assert set(flat) == expected

    # Each part carries only media belonging to that specific bucket.
    part1_ids = set(result[0][1])
    assert part1_ids == {
        m.id
        for m in media
        if m.status == "uploaded" and m.post_id == post.id and m.segment_id is None
    }
    for (_content, ids), seg in zip(result[1:], segments):
        assert set(ids) == {
            m.id
            for m in media
            if m.status == "uploaded"
            and m.post_id == post.id
            and m.segment_id == seg.id
        }


# --------------------------------------------------------------------------- #
# P18 — apply_thread_edit_core structural invariants.
# --------------------------------------------------------------------------- #
@st.composite
def _parts_and_permutation(draw, min_size=2):
    parts = draw(st.lists(_part, min_size=min_size, max_size=6))
    order = draw(st.permutations(list(range(1, len(parts) + 1))))
    return parts, list(order)


@given(_parts_and_permutation())
def test_reorder_is_permutation(data):
    parts, order = data
    state = _make_state(parts)
    archived_before = len(state["archived_posts"])

    res = thread_reorder_parts_core(state, "post-1", order)
    assert res["success"] is True

    new_parts = _read_parts(state)
    # Reorder preserves the exact multiset of parts.
    assert Counter(new_parts) == Counter(parts)
    # ...and places them in the requested order.
    assert new_parts == [parts[i - 1] for i in order]
    # A snapshot of the prior thread was archived (grows by exactly one).
    assert len(state["archived_posts"]) == archived_before + 1


@given(
    parts=st.lists(_part, min_size=2, max_size=6),
    idx=st.data(),
)
def test_remove_drops_exactly_one(parts, idx):
    index = idx.draw(st.integers(1, len(parts)))
    state = _make_state(parts)

    res = thread_remove_part_core(state, "post-1", index)
    assert res["success"] is True

    new_parts = _read_parts(state)
    # Exactly one fewer part.
    assert len(new_parts) == len(parts) - 1
    # The removed part is the one at `index`; everything else is preserved.
    expected = parts[: index - 1] + parts[index:]
    assert new_parts == expected
    assert Counter(new_parts) == Counter(parts) - Counter([parts[index - 1]])


@given(
    parts=st.lists(_part, min_size=1, max_size=6),
    content=_part,
)
def test_append_grows_by_one(parts, content):
    state = _make_state(parts)

    res = thread_add_part_core(state, "post-1", content, 0)  # position 0 = append
    assert res["success"] is True

    new_parts = _read_parts(state)
    # Exactly one more part, appended at the end.
    assert len(new_parts) == len(parts) + 1
    assert new_parts == list(parts) + [content]


# A pre-existing archived history that a rejected edit must leave untouched.
_archived_history = st.lists(
    st.fixed_dictionaries(
        {
            "id": st.text(min_size=1, max_size=8),
            "post": _text,
            "archived_at": st.text(min_size=1, max_size=8),
        }
    ),
    max_size=4,
)


@given(
    parts=st.lists(_part, min_size=1, max_size=4),
    archived=_archived_history,
    reject_kind=st.sampled_from(["empty", "over_limit"]),
)
def test_rejected_edit_leaves_archived_byte_identical(parts, archived, reject_kind):
    if reject_kind == "empty":
        # All-empty parts -> rejected before any archiving happens.
        state = _make_state(parts, archived=archived)
        new_parts = ["", "   ", "\t"]
        validate_texts = None
    else:
        # A part over the platform per-part limit -> rejected on validation.
        state = _make_state(parts, platform="x", archived=archived)
        new_parts = ["a" * 281]  # X limit is 280
        validate_texts = None

    before = copy.deepcopy(state["archived_posts"])
    before_repr = repr(state["archived_posts"])

    res = apply_thread_edit_core(state, "post-1", new_parts, "reject-test", validate_texts)

    assert res["success"] is False
    # archived_posts is byte-identical (unchanged) after a rejected edit.
    assert state["archived_posts"] == before
    assert repr(state["archived_posts"]) == before_repr

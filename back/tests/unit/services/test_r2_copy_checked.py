"""A browser can write its upload again while its link lives: between the size check of a confirm and the copy
that makes the file the account's. The copy is then held to the size that was checked."""

from __future__ import annotations

import pytest

from app.services import r2_storage
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)


def test_a_copy_bigger_than_what_was_checked_is_deleted_and_refused(r2):
    r2_storage.upload_bytes("chat-incoming/u/post-1", b"x" * 10, "image/png")
    r2_storage.copy_object("chat-incoming/u/post-1", "u/library/a.png", at_most=10)
    assert r2_storage.head_object("u/library/a.png") is not None

    r2_storage.upload_bytes("chat-incoming/u/post-1", b"x" * 500, "image/png")  # written again after its check
    with pytest.raises(r2_storage.SourceChanged) as refused:
        r2_storage.copy_object("chat-incoming/u/post-1", "u/library/b.png", at_most=10)
    assert refused.value.status_code == 409 and refused.value.code == "upload_changed"
    assert r2_storage.head_object("u/library/b.png") is None


def test_a_copy_with_no_size_to_hold_it_to_is_as_before(r2):
    r2_storage.upload_bytes("u/library/a.png", b"x" * 500, "image/png")
    r2_storage.copy_object("u/library/a.png", "u/library/b.png")
    assert r2_storage.head_object("u/library/b.png")["ContentLength"] == 500

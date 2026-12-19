"""The request id a caller may send: short and plain, or ours instead (``main.request_id_middleware``)."""

import pytest


@pytest.mark.parametrize("sent,kept", [
    ("req-1_a.b", True), ("a" * 64, True), ("a" * 65, False), ("a b", False), ("<script>", False), ("", False),
])
def test_only_a_plain_request_id_is_taken(client, sent, kept):
    answered = client.get("/api/meta/data-deletion/status", headers={"x-request-id": sent}).headers["x-request-id"]
    assert (answered == sent) is kept and answered

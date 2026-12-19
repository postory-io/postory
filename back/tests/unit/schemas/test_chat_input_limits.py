"""The inbound size caps on the chat surface (``app.schemas.session``).

Chat credits are metered per REQUEST (``CREDIT_COST_CHAT = 1.0``), never per
token, and nothing downstream truncates the CURRENT turn: ``domain_entry_node``
stashes ``message`` whole into ``_turn_message`` and ``build_consultant_payload``
interpolates it whole into the consultant prompt (only PRIOR turns get the
500-char tail treatment). With nginx allowing a 100 MB body, one credit bought a
~1M-token prompt through the router, the planner and the consultant.

So the Pydantic cap IS the meter here — deleting it is not a validation nicety,
it re-opens an unbounded spend-per-credit. These tests pin:

* the cap exists on every field that reaches a prompt (``message`` on both entry
  points, dropdown slugs/names);
* it is still generous enough for the paste the UI invites — the textarea has no
  ``maxLength`` and the "format" placeholder literally says "Paste the text you
  want to format", so a full long-form article must go through untouched.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.session import (
    MAX_CHAR_LIMIT,
    MAX_CHAT_MESSAGE_CHARS,
    MAX_LANGUAGE_OPTIONS,
    MAX_OPTION_CHARS,
    MIN_CHAR_LIMIT,
    CreateSessionRequest,
    DropdownOption,
    SendMessageRequest,
)


# ─── message cap ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("schema", [CreateSessionRequest, SendMessageRequest])
def test_oversized_message_is_rejected(schema):
    """Both chat entry points cap the turn; /messages is the metered one."""
    with pytest.raises(ValidationError) as exc:
        schema(message="x" * (MAX_CHAT_MESSAGE_CHARS + 1))
    assert "message" in str(exc.value)


@pytest.mark.parametrize("schema", [CreateSessionRequest, SendMessageRequest])
def test_message_at_the_cap_is_accepted(schema):
    body = "x" * MAX_CHAT_MESSAGE_CHARS
    assert schema(message=body).message == body


def test_cap_clears_a_pasted_long_form_article():
    """The cap has to survive the product's own worst legitimate input.

    25,000 chars is the X long-form ceiling that already caps
    ``AssistantEditRequest.post_text`` — the largest single artifact anywhere in
    this product. A chat message can carry a whole article to repurpose, so the
    cap sits well above it; if someone ever tightens it below, this fails.
    """
    assert MAX_CHAT_MESSAGE_CHARS >= 2 * 25_000
    article = "Word " * 8_000  # ~8k words, 40k chars
    assert SendMessageRequest(message=article).message == article


# ─── dropdown options ────────────────────────────────────────────────────────


@pytest.mark.parametrize("field", ["slug", "name"])
def test_dropdown_option_fields_are_capped(field):
    """`model.name` is copied verbatim into session state and replayed to the UI."""
    payload = {"slug": "sonnet", "name": "Sonnet", field: "x" * (MAX_OPTION_CHARS + 1)}
    with pytest.raises(ValidationError):
        DropdownOption(**payload)


def test_language_list_is_bounded():
    """An unbounded list is an unbounded write into session state."""
    one = {"slug": "en", "name": "English"}
    with pytest.raises(ValidationError):
        SendMessageRequest(
            message="hi", languages=[one] * (MAX_LANGUAGE_OPTIONS + 1)
        )
    # The dropdown offers 20; that must stay comfortably inside the cap.
    assert SendMessageRequest(message="hi", languages=[one] * 20).languages is not None


# ─── char_limit bounds ───────────────────────────────────────────────────────


@pytest.mark.parametrize("schema", [CreateSessionRequest, SendMessageRequest])
@pytest.mark.parametrize("bad", [0, -1, MAX_CHAR_LIMIT + 1])
def test_char_limit_outside_the_band_is_rejected(schema, bad):
    """0 means two different things one layer apart: `_get_char_limit_display`
    tests `if limit:` and reports "not set", while `resolve_char_limit` tests
    `is not None` and hands the writer an absolute 0-character target — which
    then burns the whole retry loop in `pipeline/edits.py`. Negatives take the
    same path."""
    with pytest.raises(ValidationError) as exc:
        schema(message="hi", char_limit=bad)
    assert "char_limit" in str(exc.value)


@pytest.mark.parametrize("schema", [CreateSessionRequest, SendMessageRequest])
@pytest.mark.parametrize("good", [MIN_CHAR_LIMIT, 280, MAX_CHAR_LIMIT])
def test_char_limit_inside_the_band_is_accepted(schema, good):
    assert schema(message="hi", char_limit=good).char_limit == good


def test_char_limit_null_is_still_allowed_because_it_is_the_clear_sentinel():
    """`send_message_route` reads `model_fields_set`, so an explicit null is how
    the drawer's Clear button removes the limit. The bounds must not turn that
    into a 422."""
    req = SendMessageRequest(message="hi", char_limit=None)
    assert req.char_limit is None
    assert "char_limit" in req.model_fields_set
    # Omitted is the other half of the sentinel: leave the session's value alone.
    assert "char_limit" not in SendMessageRequest(message="hi").model_fields_set

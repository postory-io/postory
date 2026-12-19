"""The terminal rescue message follows the raw user's chat language."""

import pytest

from app.services.agent_run_rescue import (
    RESCUE_CANCELLED, RESCUE_FAILED, RESCUE_TIMEOUT, format_rescue_message,
)


@pytest.mark.parametrize("reason,headline", [
    (RESCUE_CANCELLED, "Генерацію зупинено."),
    (RESCUE_TIMEOUT, "Генерація тривала надто довго"),
    (RESCUE_FAILED, "Сталася помилка"),
])
def test_ukrainian_rescue_has_localized_terminal_line(reason, headline):
    message = format_rescue_message(reason, {}, "uk")
    assert message.startswith(headline)
    assert "Nothing had been generated" not in message
    assert ("Спробуйте" in message) is (reason != RESCUE_CANCELLED)


@pytest.mark.parametrize("number,post_form", [
    (1, "1 готовий допис"), (2, "2 готові дописи"),
    (4, "4 готові дописи"), (5, "5 готових дописів"),
    (11, "11 готових дописів"), (14, "14 готових дописів"),
    (21, "21 готовий допис"),
])
def test_ukrainian_rescue_plural(number, post_form):
    message = format_rescue_message(RESCUE_TIMEOUT, {
        "posts_kept": number, "updates_applied": number, "posts_archived": number,
    }, "uk")
    assert post_form in message
    assert "прав" in message and "архіві" in message


def test_default_rescue_language_preserves_existing_english_output():
    assert format_rescue_message(RESCUE_FAILED, {}, "en") == format_rescue_message(RESCUE_FAILED, {})

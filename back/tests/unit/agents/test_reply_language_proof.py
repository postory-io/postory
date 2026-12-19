"""D: a Russian reply needs a Russian word the user wrote.

On GPT-6 Luna the router read «…» into "…"
and set reply_language "Russian": the posts
and the reply came in Russian to a Ukrainian user. The router now quotes its
evidence word (``language_quote``); a Russian read whose word is not in the
message falls back to the UI's language, else to none (the kept one).
"""

from __future__ import annotations

from app.agents.graph.reply_language import proven_language
from app.agents.graph.route_decision import RouteDecision, parse_language_quote
from app.agents.shared.constants import UI_LOCALE_KEY

UK = "Напиши пост про нашу пекарню і заплануй його на завтра на 9 ранку"
RU = "Напиши пост про нашу пекарню и запланируй его на завтра"


def test_an_invented_russian_word_never_makes_the_reply_russian():
    assert proven_language({"_turn_message": UK, UI_LOCALE_KEY: "uk"}, "Russian", "запланируй") == "Ukrainian"
    assert proven_language({"_turn_message": UK, UI_LOCALE_KEY: "en"}, "Russian", "запланируй") == "English"
    assert proven_language({"_turn_message": "write a post about tea"}, "Russian", "") == ""  # API turn: kept


def test_a_russian_word_the_user_wrote_keeps_russian_and_other_languages_pass():
    assert proven_language({"_turn_message": RU, UI_LOCALE_KEY: "uk"}, "Russian", "запланируй") == "Russian"
    assert proven_language({"_turn_message": UK}, "Ukrainian", "") == "Ukrainian"
    assert proven_language({"_turn_message": "escribe un post"}, "Spanish", "") == "Spanish"


def test_the_router_output_carries_the_quote():
    out = RouteDecision(intent="CREATE", reply_language="Ukrainian", language_quote=" заплануй ").model_dump()
    assert parse_language_quote(out) == "заплануй" and parse_language_quote({}) == ""

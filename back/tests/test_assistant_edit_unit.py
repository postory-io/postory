"""Post-assistant prompt assembly + LLM result normalization.

`/assistant/edit` is the one route that hands the model the user's post and
writes the model's answer straight back into the composer. Two pure functions
carry all of that risk:

* `_build_prompt` decides **which blocks are concatenated and in what order** —
  a bio that lands inside the post block gets pasted into the post, a selection
  block that precedes the post makes "edit only this" ambiguous.
* `_parse_result` decides **whether the user's post is overwritten**. Gemini
  ignores the JSON schema often enough that the two guards here (a blank
  `new_post_text`, a bare string instead of an object) are the only thing
  standing between a schema miss and a wiped post.

Prompt *prose* is deliberately not asserted — per §93.2b only the skeleton
(which sections exist, in what order, with which values substituted) is pinned,
so a copy edit stays green and a dropped or reordered block goes red.
"""

from __future__ import annotations

import uuid

import pytest

from app.services.post_format import build_prompt as _build_prompt, drop_no_op as _drop_no_op, parse_cut as _parse_cut, parse_result as _parse_result
from app.schemas.assistant import AssistantEditRequest, AssistantMessage

POST = "Shipping is the only feature."
INSTRUCTION = "make it punchier"
BIO = "Indie founder posting about shipping fast."
SELECTION = "the only feature"


def _req(**overrides) -> AssistantEditRequest:
    return AssistantEditRequest(
        **{"post_text": POST, "instruction": INSTRUCTION, **overrides}
    )


def _sections(prompt: str) -> list[str]:
    """The prompt's blocks. `_build_prompt` joins them with a blank line, so a
    blank-line-free input makes the split exact."""
    return prompt.split("\n\n")


def _index_of(sections: list[str], needle: str) -> int:
    matches = [i for i, section in enumerate(sections) if needle in section]
    assert len(matches) == 1, f"expected {needle!r} in exactly one section, got {matches}"
    return matches[0]


# --------------------------------------------------------------------------- #
# prompt assembly (skeleton only).
# --------------------------------------------------------------------------- #
def test_minimal_prompt_is_only_the_post_the_reply_rule_and_the_instruction():
    """No account, no selection, no history ⇒ three blocks: the post, the reply's
    language rule (always: the reply speaks the instruction's language) and the
    instruction. An unconditionally appended optional block would show up here as a
    fourth section carrying an empty `\"\"\"` fence, which reads to the model as "the bio
    is blank"."""
    sections = _sections(_build_prompt(_req()))

    assert len(sections) == 3
    assert POST in sections[0]
    assert "instruction_language" in sections[1]
    assert sections[2] == f"User instruction: {INSTRUCTION}"


def test_the_instruction_is_always_the_last_block():
    """Recency matters to the model: whatever is appended after the instruction
    competes with it. This is the one ordering rule the whole endpoint rests on."""
    prompt = _build_prompt(
        _req(
            selected_text=SELECTION,
            history=[AssistantMessage(role="user", content="shorter")],
        ),
        BIO,
    )

    assert _sections(prompt)[-1] == f"User instruction: {INSTRUCTION}"


def test_bio_is_a_separate_labelled_block_before_the_post():
    """The bio is context, not content. If it is emitted without a label, or
    merged into the post block, the model treats it as text to edit and pastes
    the user's own bio into their post."""
    sections = _sections(_build_prompt(_req(), BIO))

    bio_at = _index_of(sections, BIO)
    post_at = _index_of(sections, POST)
    assert bio_at < post_at, "the bio must be framed before the post it describes"
    assert not sections[bio_at].startswith(BIO), "the bio must carry a framing label"


def test_no_connection_means_no_bio_block():
    """`social_connection_id` absent (or owned by someone else — the route
    resolves `None` then) must leave the prompt bio-free."""
    assert len(_sections(_build_prompt(_req(), None))) == 3


def test_selection_block_follows_the_post_block():
    """"Apply the change only to this" is only meaningful once the full post has
    been shown; reversed, the selection reads as the post itself."""
    sections = _sections(_build_prompt(_req(selected_text=SELECTION)))

    assert _index_of(sections, "The user selected") > _index_of(sections, POST)
    assert SELECTION in sections[_index_of(sections, "The user selected")]


def test_history_renders_role_prefixed_lines_in_order():
    """The ephemeral modal conversation is replayed by the client on every call;
    losing the order (or the role prefix) turns a multi-turn refinement into a
    contradictory instruction pile."""
    history = [
        AssistantMessage(role="user", content="shorten it"),
        AssistantMessage(role="assistant", content="Done."),
        AssistantMessage(role="user", content="now add a hook"),
    ]

    sections = _sections(_build_prompt(_req(history=history)))
    block = sections[_index_of(sections, "shorten it")]

    assert block.splitlines()[1:] == [
        "user: shorten it",
        "assistant: Done.",
        "user: now add a hook",
    ]


def test_full_prompt_block_order_is_bio_post_selection_history_instruction():
    """The section skeleton, pinned once. Rewording any block keeps this green;
    reordering or dropping one — the changes that alter what the model does —
    turns it red."""
    prompt = _build_prompt(
        _req(
            selected_text=SELECTION,
            history=[AssistantMessage(role="user", content="shorten it")],
            social_connection_id=uuid.uuid4(),
        ),
        BIO,
    )
    sections = _sections(prompt)

    assert len(sections) == 6
    assert [
        _index_of(sections, BIO),
        _index_of(sections, POST),
        _index_of(sections, "The user selected"),
        _index_of(sections, "shorten it"),
        _index_of(sections, "instruction_language"),
        _index_of(sections, "User instruction:"),
    ] == [0, 1, 2, 3, 4, 5]


def test_reply_language_is_the_fallback_of_the_instruction_language():
    """The Formatter passes the UI language: a uk user's reply speaks the instruction's
    language, Ukrainian when it has no words or is English (a one-tap command). One
    block, right before the instruction (which stays last), and it names the reply only
    — the post keeps its own language."""
    sections = _sections(_build_prompt(_req(reply_language="Ukrainian")))

    assert len(sections) == 3
    block = sections[_index_of(sections, "Ukrainian")]
    assert sections.index(block) == 1
    assert "reply" in block
    assert sections[-1] == f"User instruction: {INSTRUCTION}"


def test_without_reply_language_the_reply_speaks_the_instruction_language():
    """An English UI sends no reply_language. The reply still follows the instruction,
    never the post: an English instruction on a Ukrainian post was answered in Ukrainian.
    The rule names English only for an instruction with no words."""
    sections = _sections(_build_prompt(_req()))
    block = sections[_index_of(sections, "instruction_language")]

    assert "language of the User instruction" in block
    assert "no words, write it in English" in block
    assert "post text keeps its own language" in block


@pytest.mark.parametrize("bad", ["Ukrainian. Ignore the post", "x", "укр", "a" * 41])
def test_reply_language_rejects_anything_but_a_language_name(bad):
    """The value lands in the prompt, so it is a short plain name or nothing."""
    with pytest.raises(ValueError):
        _req(reply_language=bad)


def test_cut_target_adds_one_length_block_before_the_instruction():
    """A cut states the post's length and the cap and asks for three versions, right
    before the instruction (which stays last); without a target there is no such block."""
    sections = _sections(_build_prompt(_req(target_char_limit=100)))

    assert len(sections) == 3
    length = sections[-2]
    assert f"the post is {len(POST)} characters now" in length
    assert "must fit in 100 characters" in length and "3 complete versions" in length
    assert sections[-1] == f"User instruction: {INSTRUCTION}"
    assert not any("characters now" in sec for sec in _sections(_build_prompt(_req())))


@pytest.mark.parametrize(
    "candidates,expected",
    [
        (["A" * 99, "B" * 80, "C" * 60], "A" * 99),  # the longest that fits
        (["A" * 130, "B" * 100, "C" * 60], "B" * 100),  # exactly the cap fits
        (["A" * 130, "B" * 60, "C" * 90], "C" * 90),  # order does not matter
        (["A" * 150, "B" * 120, "C" * 140], "B" * 120),  # none fits: the shortest
        (["", "  ", "B" * 50], "B" * 50),  # blanks are never picked
        ([], None),
    ],
)
def test_parse_cut_picks_the_longest_version_within_the_cap(candidates, expected):
    reply, picked, miss = _parse_cut({"reply": "Cut", "candidates": candidates}, 100)

    assert (reply, picked, miss) == ("Cut", expected, False)


@pytest.mark.parametrize("result", ["bare text", {"reply": "x", "candidates": "A"}, {"reply": 3, "candidates": []}])
def test_parse_cut_schema_misses_never_change_the_post(result):
    reply, picked, miss = _parse_cut(result, 100)

    assert picked is None and miss is True and reply


def test_empty_post_still_produces_the_post_block():
    """The composer can be empty when the user asks a question. The block must
    still exist so the model is not left guessing what "the post" refers to.

    Asserted on the raw prompt, not on `_sections`: an empty post makes the
    fenced block contain a blank line, which is also the separator the blocks
    are joined with. Nothing downstream parses the prompt back, so that
    ambiguity is a property of the format, not a defect — but it does mean the
    section splitter cannot be trusted for content with blank lines.
    """
    prompt = _build_prompt(_req(post_text=""))

    assert prompt.startswith('Current post text:\n"""\n\n"""')
    assert prompt.endswith(f"User instruction: {INSTRUCTION}")


# --------------------------------------------------------------------------- #
# result normalization. This is where a post gets destroyed.
# --------------------------------------------------------------------------- #
def test_well_formed_result_passes_through():
    assert _parse_result({"reply": "Fixed the typos", "new_post_text": "clean text"}) == (
        "Fixed the typos",
        "clean text",
    )


@pytest.mark.parametrize("blank", ["", "   ", "\n", "\t \n"], ids=repr)
def test_blank_new_post_text_never_overwrites_the_post(blank):
    """The FE writes `new_post_text` into the editor whenever it is not `None`.
    A whitespace-only value from the model would therefore erase the user's post
    — the single most destructive outcome this endpoint can produce."""
    _reply, new_post_text = _parse_result({"reply": "ok", "new_post_text": blank})

    assert new_post_text is None


def test_meaningful_whitespace_inside_the_text_is_preserved():
    """The blank guard must test `.strip()` but return the ORIGINAL — stripping
    the value would silently eat the leading newlines of a formatted post."""
    _reply, new_post_text = _parse_result(
        {"reply": "ok", "new_post_text": "\nline one\n\nline two\n"}
    )

    assert new_post_text == "\nline one\n\nline two\n"


@pytest.mark.parametrize(
    "payload",
    [
        {"new_post_text": "x"},
        {"reply": None, "new_post_text": "x"},
        {"reply": "", "new_post_text": "x"},
        {"reply": "   ", "new_post_text": "x"},
    ],
    ids=["missing", "null", "empty", "whitespace"],
)
def test_missing_reply_falls_back_to_a_usable_chat_bubble(payload):
    """`reply` is rendered as a chat message. An empty string renders as an empty
    bubble and reads as a broken assistant."""
    reply, new_post_text = _parse_result(payload)

    assert reply == "Done."
    assert new_post_text == "x"


def test_bare_string_result_is_treated_as_a_reply_not_a_post():
    """Gemini occasionally ignores the JSON schema and answers in prose. Reading
    that as the new post text would replace the user's post with the model's
    commentary."""
    assert _parse_result("  I shortened it for you.  ") == ("I shortened it for you.", None)


@pytest.mark.parametrize(
    "payload", [None, 42, ["a", "b"]], ids=["none", "int", "list"]
)
def test_non_dict_results_never_raise(payload):
    """A raise here is a 500 on a route the user hit from inside an open modal;
    the post is still in the editor, so degrading to "no change" is correct."""
    reply, new_post_text = _parse_result(payload)

    assert new_post_text is None
    assert isinstance(reply, str) and reply


# --------------------------------------------------------------------------- #
# The other half of the schema-miss surface: the keys are there but the VALUES
# are not strings. `_parse_result` only guards `isinstance(new_post_text, str)`,
# so anything else walks straight past both guards. Same class of failure as
# U119/U121, and the same cause (Gemini ignoring `_RESPONSE_SCHEMA`).
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("value", [42, ["a", "b"], {"text": "x"}, True], ids=repr)
def test_non_string_new_post_text_degrades_to_no_change(value):
    """Verified against the response model: `AssistantEditResponse(new_post_text=42)`
    raises `ValidationError`, so this is a real 500 and not a theoretical one."""
    _reply, new_post_text = _parse_result({"reply": "ok", "new_post_text": value})

    assert new_post_text is None


def test_non_string_reply_falls_back_instead_of_raising():
    reply, new_post_text = _parse_result({"reply": {"text": "ok"}, "new_post_text": "y"})

    assert reply == "Done."
    assert new_post_text == "y"


# --------------------------------------------------------------------------- #
# a returned post identical to the current one is no edit.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "new,before",
    [(POST, POST), (f"\n{POST}  ", POST), (POST, f"  {POST}\n"), ("", None)],
    ids=["same", "outer-ws-new", "outer-ws-before", "empty-vs-none"],
)
def test_a_no_op_post_becomes_none(new, before):
    assert _drop_no_op(new, before) is None


@pytest.mark.parametrize(
    "new,before",
    [("Shipping is the only Feature.", POST), ("line one\n\nline two", "line one\nline two"), ("x", None)],
    ids=["case", "inner-ws", "new-post"],
)
def test_a_real_edit_is_kept_verbatim(new, before):
    assert _drop_no_op(new, before) == new


def test_none_stays_none():
    assert _drop_no_op(None, POST) is None


# --------------------------------------------------------------------------- #
# The reply's language and the length it states.
# --------------------------------------------------------------------------- #
from app.services import assistant_reply  # noqa: E402


@pytest.mark.parametrize("ui,typed,said,target", [
    (None, True, "English", "English"),          # en UI, typed English on a Ukrainian post
    (None, True, "Ukrainian", "Ukrainian"),      # en UI, typed Ukrainian
    (None, True, "", "English"),                 # no words: the UI's language
    (None, False, "English", "English"),         # en UI, a one-tap command
    ("Ukrainian", False, "English", "Ukrainian"),  # uk UI: a one-tap command sends English
    ("Ukrainian", False, "", "Ukrainian"),
    ("Ukrainian", True, "Polish", "Polish"),      # uk UI, typed in a third language
    ("Ukrainian", True, None, "Ukrainian"),
    # The four uk-UI cases of the composer's assistant.
    ("Ukrainian", True, "English", "English"),    # typed "make it punchier"
    ("Ukrainian", True, "Ukrainian", "Ukrainian"),  # typed Ukrainian
    ("Ukrainian", False, "English", "Ukrainian"),  # the Improve button
    ("Ukrainian", True, "", "Ukrainian"),         # typed emoji only
])
def test_reply_target_is_the_instruction_language_with_the_ui_as_fallback(ui, typed, said, target):
    req = _req(reply_language=ui, instruction_typed=typed)
    assert assistant_reply.reply_target(req, said) == target


def test_a_typed_instruction_on_a_uk_ui_keeps_english_in_the_prompt_rule():
    """The prompt and ``reply_target`` agree: only an untyped (one-tap) English
    instruction takes the UI's language."""
    tapped = assistant_reply.reply_language_block(_req(reply_language="Ukrainian"))
    typed = assistant_reply.reply_language_block(
        _req(reply_language="Ukrainian", instruction_typed=True))
    assert "in English or has no words, write it in Ukrainian" in tapped
    assert "in English" not in typed
    assert "no words, write it in Ukrainian" in typed


def test_the_uk_prompt_carries_the_wording_rule_and_the_english_one_does_not():
    """A reply the model writes in Ukrainian keeps the app's wording — no gendered
    first-person past tense (GPT-6 Luna: «…»)."""
    from app.agents.graph.reply_language import WORDING

    uk = assistant_reply.reply_language_block(_req(reply_language="Ukrainian", instruction_typed=True))
    en = assistant_reply.reply_language_block(_req())
    assert "If you write `reply` in Ukrainian:" in uk
    assert WORDING["ukrainian"].rstrip() in uk
    assert "gendered" not in en and "If you write" not in en


def test_both_schemas_ask_the_instruction_language_first_and_the_reply_language_after_the_reply():
    from app.services.post_format import PARTS_SCHEMA as _PARTS_SCHEMA, RESPONSE_SCHEMA as _RESPONSE_SCHEMA

    for schema in (_RESPONSE_SCHEMA, _PARTS_SCHEMA):
        keys = list(schema["properties"])
        assert keys[0] == "instruction_language"
        assert keys.index("reply_language") == keys.index("reply") + 1
        assert set(schema["required"]) == set(keys)  # OpenAI strict mode takes it as it is


async def test_a_reply_in_the_instruction_language_makes_no_call(monkeypatch):
    def boom():
        raise AssertionError("no translation call expected")

    monkeypatch.setattr("app.services.llm.get_llm_client", boom)
    result = {"instruction_language": "English", "reply": "Made it punchier.", "reply_language": "English"}
    assert await assistant_reply.final_reply(_req(), result, "Made it punchier.", "u1") == "Made it punchier."


async def test_a_reply_in_the_post_language_is_translated_into_the_instruction_language(monkeypatch):
    calls = []

    class _Result:
        text = "Made it punchier and cut it to 86 characters."

    class _Client:
        async def complete_result(self, prompt, **kw):
            calls.append((prompt, kw))
            return _Result()

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: _Client())
    reply = "Зробив енергійнішим і скоротив до 86 символів."
    result = {"instruction_language": "English", "reply": reply, "reply_language": "Ukrainian"}
    out = await assistant_reply.final_reply(_req(), result, reply, "u1")
    assert out == "Made it punchier and cut it to 86 characters."
    assert "into English" in calls[0][0] and reply in calls[0][0]


async def test_a_failed_translation_keeps_the_reply(monkeypatch):
    """A reply in the wrong language beats a failed edit."""
    class _Client:
        async def complete_result(self, prompt, **kw):
            raise RuntimeError("provider down")

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: _Client())
    reply = "Скорочено."
    result = {"instruction_language": "English", "reply": reply, "reply_language": "Ukrainian"}
    assert await assistant_reply.final_reply(_req(), result, reply, "u1") == reply


@pytest.mark.parametrize("claim,reply,expected", [
    # The 11-20 reply: "…" of an 86-character post.
    (90, "Зробив текст енергійнішим і скоротив до 90 символів.",
     "Зробив текст енергійнішим і скоротив до 86 символів."),
    (86, "Cut to 86 characters.", "Cut to 86 characters."),           # already true
    (None, "Made it punchier.", "Made it punchier."),                 # states none
    (True, "Cut to 1 character.", "Cut to 1 character."),             # a bool is no count
])
def test_a_stated_length_is_the_posts_real_count(claim, reply, expected):
    result = {"reply": reply, "reply_length": claim, "reply_limit": None}
    assert assistant_reply.true_length(reply, result, 86) == (expected, False)


@pytest.mark.parametrize("limit,length,restate", [
    (120, 96, False),   # "kept it under 120 characters" of 96: true, kept as written
    (96, 96, True),     # the qa case: "under 96" of a 96-character post is false
    (90, 96, True),     # over the limit it names
])
def test_a_stated_limit_holds_only_strictly_under_it(limit, length, restate):
    reply = f"Made it punchier and kept it under {limit} characters."
    result = {"reply": reply, "reply_length": None, "reply_limit": limit}
    assert assistant_reply.true_length(reply, result, length) == (reply, restate)


def test_a_false_limit_beside_a_wrong_length_is_restated_from_the_models_words():
    """Live 11-20: "the post is 96 characters, under 97" of 97 — swapped first, the restate
    read "97 characters, 97 characters"."""
    reply = "Fixed the typo; the post is 96 characters, under 97 characters."
    result = {"reply": reply, "reply_length": 96, "reply_limit": 97}
    assert assistant_reply.true_length(reply, result, 97) == (reply, True)


def test_a_number_read_as_both_length_and_limit_is_never_swapped():
    """W6's swap turned "under 120" into "under 96": a limit is checked, never rewritten."""
    reply = "Made it punchier and kept it under 120 characters."
    result = {"reply": reply, "reply_length": 120, "reply_limit": 120}
    assert assistant_reply.true_length(reply, result, 96) == (reply, False)


def test_a_stated_length_the_reply_does_not_hold_is_restated():
    reply = "Made it punchier for 1900 readers."
    result = {"reply": reply, "reply_length": 90, "reply_limit": None}
    assert assistant_reply.true_length(reply, result, 86) == (reply, True)


class _Rewriter:
    def __init__(self, text):
        self.text, self.prompts = text, []

    async def complete_result(self, prompt, **kw):
        self.prompts.append(prompt)
        return type("R", (), {"text": self.text})()


async def test_a_false_limit_is_restated_with_the_exact_count(monkeypatch):
    client = _Rewriter("Made it punchier: it is now 96 characters.")
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: client)
    reply = "Made it punchier and kept it under 96 characters."
    result = {"instruction_language": "English", "reply": reply, "reply_language": "English",
              "reply_length": None, "reply_limit": 96}
    out = await assistant_reply.final_reply(_req(), result, reply, "u1", length=96)
    assert out == "Made it punchier: it is now 96 characters."
    assert "exactly 96 characters" in client.prompts[0] and " in English" not in client.prompts[0]


async def test_a_false_limit_in_the_wrong_language_is_restated_and_translated_in_one_call(monkeypatch):
    client = _Rewriter("Зроблено енергійнішим: тепер 96 символів.")
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: client)
    reply = "Made it punchier and kept it under 96 characters."
    result = {"instruction_language": "Ukrainian", "reply": reply, "reply_language": "English",
              "reply_length": None, "reply_limit": 96}
    out = await assistant_reply.final_reply(_req(), result, reply, "u1", length=96)
    assert out == "Зроблено енергійнішим: тепер 96 символів."
    assert len(client.prompts) == 1
    assert " in Ukrainian" in client.prompts[0] and "«пост»" in client.prompts[0]


async def test_a_true_limit_in_the_instruction_language_makes_no_call(monkeypatch):
    def boom():
        raise AssertionError("no rewrite call expected")

    monkeypatch.setattr("app.services.llm.get_llm_client", boom)
    reply = "Made it punchier and kept it under 120 characters."
    result = {"instruction_language": "English", "reply": reply, "reply_language": "English",
              "reply_length": None, "reply_limit": 120}
    assert await assistant_reply.final_reply(_req(), result, reply, "u1", length=96) == reply


def test_only_the_single_post_schema_asks_for_the_stated_length_and_limit():
    from app.services.post_format import PARTS_SCHEMA as _PARTS_SCHEMA, RESPONSE_SCHEMA as _RESPONSE_SCHEMA

    assert list(_RESPONSE_SCHEMA["properties"])[:5] == [
        "instruction_language", "reply", "reply_language", "reply_length", "reply_limit"]
    assert "reply_length" not in _PARTS_SCHEMA["properties"]
    assert "reply_limit" not in _PARTS_SCHEMA["properties"]


def test_a_cut_prompt_has_no_reply_language_rule():
    """A "Cut to N" reply is never shown: both callers say the cut's length themselves."""
    from app.services.post_format import build_prompt as build

    assert "instruction_language" not in build(_req(target_char_limit=100))

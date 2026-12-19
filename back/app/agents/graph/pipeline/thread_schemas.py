"""The thread planner's structured output (split out of ``schemas.py`` on the 500-line rule)."""

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.agents.graph.pipeline.schemas import (
    DESTINATION_DESCRIPTION,
    LENGTH_COUNTS_DESCRIPTION,
    QUOTE_NOTE,
    LengthCounts,
    DestinationPlatform,
    ErrorCode,
    _clean_destination,
    _clean_error_code,
    _clean_error_value,
    _clean_position,
    _clean_quote,
    clean_length_counts,
)


class ThreadOperation(BaseModel):
    """One structural thread edit, with any new text written by the planner itself."""

    action: Literal["add", "remove", "edit", "reorder", "delay"]
    post_id: str
    delay_seconds: Optional[int] = Field(default=None, description=(
        "add: wait for the NEW part; delay: wait before index, in the FINAL part order. "
        "Seconds AFTER the previous part; 0 clears, otherwise 60–7200. No wait on part 1. "
        "Text-only edits omit this field; use a separate delay operation to change an existing wait."))

    @field_validator("delay_seconds")
    @classmethod
    def _delay(cls, value: Optional[int]) -> Optional[int]:
        from app.schemas.post import normalize_delay_seconds

        return normalize_delay_seconds(value)

    position: int = Field(default=0, description="add: 1-based insert slot; 0 appends at the end.")
    index: int = Field(default=0, description="remove/edit: 1-based part index.")
    content: str = Field(default="", description=(
        "add/edit: the FULL new part text, written by you; empty on an edit of a wording rewrite "
        "with no character limit (a writer writes it)."))
    # Counts only with code's own check that content copies the message exactly (``thread_their_words``).
    their_words: bool = Field(default=False, description=(
        "add/edit: true ONLY when the User message itself gives this part's WHOLE new text ('First part: "
        "<text>', 'replace part 2 with \"<text>\"') and content copies that text exactly, complete. False for "
        "text you write, reword or shorten, and for words the message adds to a part that keeps its own."))
    order: list[int] = Field(
        default_factory=list, description="reorder: permutation of 1..N in the new order."
    )


class ThreadEditPlan(BaseModel):
    """The thread planner's structured decision."""

    @field_validator("destination_quote", "char_limit_quote", mode="before")
    @classmethod
    def _normalize_quotes(cls, v: object) -> str:
        return _clean_quote(v)

    # Named like WriterOutput.shortfall: as "note" the planner filled it with a
    # summary of its change on every edit (runs on the local stack). First in
    # the schema, so the gap is settled before any operation is written: placed
    # after them, the planner wrote a part narrating the gap, then the gap.
    shortfall: str = Field(
        default="",
        description="When the request asks for a number of items (a Top-10, 10 plugins) or content "
        "the chat's source (or the thread) does not hold: one short sentence, in the user's language, "
        "of what it lacks ('The video names only 4 plugins, so the thread lists 4.'). Empty when "
        "what was asked could be given: never a summary of the change. With nothing in the source "
        "left to add, operations stay empty. A link or detail for an item already in the thread is "
        "no such content: add every one you know with an edit op, and shortfall names only the "
        "items left without one.",
    )
    # Before the operations, so the planner settles it before it writes a part (a
    # swap of a thread's closing line with another post's came back as part 3 overwritten by
    # all of post 2's text, post 2 unchanged, "rewrote part 3", charged).
    between_posts: bool = Field(
        default=False,
        description="True when the User message MOVES or SWAPS text between a thread and another "
        "post, so both would change ('swap the closing line here with the one in post 2', 'move part "
        "3 to post 2'): then no operations. False for a copy into the thread from another post, and "
        "for every change within one post.",
    )
    # Before the operations, read off the message first (placed after them, the
    # planner left it false for "…" in 1 of 4 local runs).
    web_requested: bool = Field(
        default=False,
        description="True ONLY when the User message explicitly asks to search, look up or use the "
        "web ('use the web', 'look them up online', «пошукай в інтернеті», «заюзай веб»). No search "
        "runs in a thread edit: still plan the edit; code tells the user.",
    )
    # Default-safe: a missed flag keeps the user's words, never changes them silently.
    rewrites_wording: bool = Field(
        default=False,
        description="True ONLY when the User message asks to change the wording of existing parts: "
        "rewrite, rephrase, shorten, expand, polish, fix typos or grammar, translate, change the tone "
        "or style, replace words. False for adding (a link per item, a line, an item, a part), "
        "removing, reordering, splitting or merging parts: code then keeps every word of the "
        "user's parts.",
    )
    # A whole-thread wording change goes to the edit writer; on "shorten every part"
    # the planner sometimes emitted an edit for part 1 only, so op coverage alone missed it.
    covers_every_part: bool = Field(
        default=False,
        description="True when the User message asks for its change on the whole thread, naming no "
        "part ('shorten every part', 'make it punchier', 'rewrite the thread'). False when it names "
        "parts ('rewrite part 2', 'only the second part', 'the last two parts') or asks no change.",
    )
    operations: list[ThreadOperation] = Field(default_factory=list)
    char_limit: Optional[int] = Field(
        default=None,
        description="The most characters per part the user asks for THIS turn ('make it up to 280 "
        "characters', 'each part under 200'); null when they name no maximum.",
    )
    char_limit_quote: str = Field(
        default="",
        description=f"The words that request char_limit, with the number ('up to 280 characters'), {QUOTE_NOTE}.",
    )
    length_counts: LengthCounts = Field(default="", description=LENGTH_COUNTS_DESCRIPTION + " "
        "char_limit holds only with 'post_characters' (a whole part's characters).")
    char_limit_parts: list[int] = Field(
        default_factory=list,
        description="The 1-based parts the user limits char_limit to ('only the second part' -> [2]); "
        "empty = every part.",
    )
    char_limit_post_ids: list[str] = Field(
        default_factory=list,
        description="With NO post selected: the ids of the posts the user limits char_limit to; "
        "empty = the selected post, or every post when none is selected.",
    )
    destination_platform: Optional[DestinationPlatform] = Field(
        default=None, description=DESTINATION_DESCRIPTION,
    )
    destination_quote: str = Field(
        default="",
        description=f"The words that name destination_platform ('a Threads post', 'for Bluesky'), {QUOTE_NOTE}.",
    )

    @field_validator("destination_platform", mode="before")
    @classmethod
    def _normalize_destination(cls, v: object) -> Optional[str]:
        return _clean_destination(v)
    error: str = Field(
        default="",
        description="Set ONLY when the request can't be executed (e.g. no thread post exists).",
    )
    error_code: ErrorCode = Field(
        default="",
        description="With error: post_not_found, needs_selection (they must pick a post first), "
        "out_of_range (a part or post number past the end), other; empty when there is no error.",
    )
    @field_validator("shortfall", mode="before")
    @classmethod
    def _normalize_shortfall(cls, v: object) -> str:
        return _clean_quote(v)

    @model_validator(mode="after")
    def _no_code_without_error(self) -> "ThreadEditPlan":
        # A code with no error text is not an error: the planner sent "out_of_range"
        # with an empty error beside the edits it made.
        if not self.error:
            self.error_code = ""
        return self

    @field_validator("error", mode="before")
    @classmethod
    def _normalize_error(cls, v: object) -> str:
        return _clean_error_value(v)

    @field_validator("error_code", mode="before")
    @classmethod
    def _normalize_error_code(cls, v: object) -> str:
        return _clean_error_code(v)

    @field_validator("char_limit", mode="before")
    @classmethod
    def _normalize_char_limit(cls, v: object) -> Optional[int]:
        position = _clean_position(v)
        return position if position and position > 0 else None

    @field_validator("length_counts", mode="before")
    @classmethod
    def _normalize_length_counts(cls, v: object) -> str:
        return clean_length_counts(v)

    @field_validator("char_limit_parts", mode="before")
    @classmethod
    def _normalize_char_limit_parts(cls, v: object) -> list[int]:
        values = v if isinstance(v, list) else []
        return sorted({p for p in (_clean_position(x) for x in values) if p and p > 0})

    @field_validator("char_limit_post_ids", mode="before")
    @classmethod
    def _normalize_char_limit_post_ids(cls, v: object) -> list[str]:
        return [str(x) for x in v if x] if isinstance(v, list) else []

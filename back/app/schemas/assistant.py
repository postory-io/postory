"""Request/response schemas for the in-modal post assistant.

The client replays chat history on each call; only verified Studio chat
edits hold bounded before/after evidence until the nightly sweep after seven days.
"""

import uuid
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, model_validator
from app.services.llm.local_ai_contracts import AiSource

# A one-tap copilot action, chosen by its button (never read from the text).
AssistantAction = Literal["improve", "shorten", "thread", "adapt"]
# Format / Fix grammar / Fix & format, chosen by its button: the server adds the user's
# format rules (``post_format.format_rules``), never the client.
QuickAction = Literal["format", "grammar", "fix-format"]
# The most parts a thread publishes (``post_variants.MAX_VARIANT_PARTS``).
MAX_PARTS = 25
# Bounds the prompt a thread can build: 25 parts of 25,000 would be 625k chars.
MAX_PARTS_TOTAL_CHARS = 60000


class AssistantMessage(BaseModel):
    """One turn of the ephemeral conversation, replayed by the client."""

    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class AssistantChannel(BaseModel):
    """A channel the post goes to, as the composer counts it: its network's label and
    the characters it is written for (None when the network sets no limit). The network
    sets the number (Facebook 63,206, a Mastodon server its own), so it has no upper bound."""

    label: str = Field(min_length=1, max_length=40)
    char_limit: Optional[int] = Field(default=None, ge=1)


class AssistantEditRequest(BaseModel):
    ai_source: AiSource = "api"
    # Cap matches the publisher's hard single-post ceiling (X long-form = 25000),
    # so any post the composer accepts can also be sent to the assistant.
    post_text: str = Field(default="", max_length=25000)
    instruction: str = Field(min_length=1, max_length=3000)
    # The substring the user highlighted in the editor, if any. When present the
    # assistant changes only that part but still returns the full post.
    selected_text: Optional[str] = Field(default=None, max_length=25000)
    # Prior turns are replayed by the client, not written to the edit audit log.
    history: list[AssistantMessage] = Field(default_factory=list, max_length=40)
    # The Formatter's formatter_modal / formatter_panel went with its page;
    # their old edit-log rows still read (assistant_edit_logs.caller is free text).
    caller: Literal[
        "studio_modal", "drafts_card", "drafts_modal", "calendar", "home", "other",
    ] = "other"
    # Opaque Studio session IDs need not be UUIDs. The server checks ownership
    # before keeping any text; invalid and foreign refs stay metadata only.
    ref_id: Optional[str] = Field(default=None, max_length=128)
    # Active account in the composer. When set, that connection's resolved bio is
    # injected as author context so edits match the account's voice. None = no
    # account selected → nothing injected.
    social_connection_id: Optional[uuid.UUID] = None
    # Set by the "Cut to N" action. When present, ONE model call writes three
    # versions of shrinking length and the server returns the longest that fits
    # (else the shortest) — one call, one billed post-assistant request. Also the
    # network's own limit, so no upper bound here either.
    target_char_limit: Optional[int] = Field(default=None, ge=1)
    # The caller's UI language as an English name ("Ukrainian"); None is English. The
    # chat `reply` speaks the instruction's language, this one when the instruction has
    # no words, or is in English and not typed (one-tap commands send English):
    # services/assistant_reply.py. The post text keeps its own language.
    reply_language: Optional[str] = Field(
        default=None, min_length=2, max_length=40, pattern=r"^[A-Za-z][A-Za-z ()-]*$",
    )
    # True when the instruction is the user's own typed text (the send box, its Try
    # again); a one-tap command (Improve, Translate, Cut to N, Adapt…) sends False. Set
    # by the caller, never read from the text.
    instruction_typed: bool = False
    # Thread mode: the active copy's parts in order (part 1 is also ``post_text``).
    # With ``parts`` or an ``action`` the model answers in parts and the response
    # carries ``new_parts``; ``target_char_limit`` is then each part's cap.
    parts: Optional[list[Annotated[str, Field(max_length=25000)]]] = Field(
        default=None, min_length=1, max_length=MAX_PARTS,
    )
    # The one part (1-based) the user works on; the others are context and come back as
    # they are. None: every part.
    edit_part: Optional[int] = Field(default=None, ge=1, le=MAX_PARTS)
    # Improve / Shorten / Make a thread / Adapt for this network. Adapt writes the
    # selected account's version, so it needs ``social_connection_id``.
    action: Optional[AssistantAction] = None
    # The channels the post goes to and each one's limit (the composer's ticked
    # channels): the model writes knowing where the copy is published.
    channels: list[AssistantChannel] = Field(default_factory=list, max_length=20)
    # Format / Fix grammar / Fix & format: the server states the action and the user's
    # format rules (``post_format``). Never with a copilot ``action``.
    quick_action: Optional[QuickAction] = None
    # The user's format rules without a quick action: Cut's "then format it" tail.
    format_rules: bool = False

    @model_validator(mode="after")
    def _check_parts_and_action(self) -> "AssistantEditRequest":
        if self.parts is not None and sum(len(p) for p in self.parts) > MAX_PARTS_TOTAL_CHARS:
            raise ValueError(f"parts total more than {MAX_PARTS_TOTAL_CHARS} characters")
        if self.edit_part is not None and self.edit_part > len(self.parts or []):
            raise ValueError("edit_part must be one of parts")
        if self.action == "adapt" and self.social_connection_id is None:
            raise ValueError("adapt needs social_connection_id")
        if self.quick_action is not None and self.action is not None:
            raise ValueError("quick_action and action are exclusive")
        return self


class AssistantEditResponse(BaseModel):
    # Short chat reply describing what was done.
    reply: str
    # Full updated post text, or None when nothing changed (a plain question).
    # Always None for a parts request: its answer is ``new_parts``.
    new_post_text: Optional[str] = None
    # A parts request's full updated copy, part by part; None when nothing changed.
    new_parts: Optional[list[str]] = None
    # For each of ``new_parts``, the 1-based part sent that it comes from (its media,
    # wait and id stay with it); None for a new part.
    part_sources: list[Optional[int]] = Field(default_factory=list)
    # The per-part cap ``new_parts`` was measured against (``post_length``), None
    # when no cap was known, and the 1-based parts still over it.
    part_limit: Optional[int] = None
    parts_over_limit: list[int] = Field(default_factory=list)
    # The typed request is (partly) something the assistant can't do, as the model judged: the
    # composer offers to go on with it in the chat, this post open there.
    needs_chat: bool = False

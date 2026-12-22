"""Reference data schemas for dropdown options."""

from pydantic import BaseModel, Field


class ReferenceItemResponse(BaseModel):
    """Base schema for reference items with description."""

    id: int
    name: str
    slug: str
    description: str | None = None
    order: int


class LanguageResponse(BaseModel):
    """Schema for language items (no description)."""

    id: int
    name: str
    slug: str
    order: int


class AIModelResponse(ReferenceItemResponse):
    """Schema for AI model items with extra fields."""

    version: str | None = None
    is_disabled: bool = False
    #: A local subscription's model: its section's ``key`` (``ModelSectionResponse``); absent on an
    #: API model and whenever no subscription mode runs (never on production).
    section: str | None = None
    #: Its name under its section's header, which says the subscription ("Claude Sonnet 5.6"); ``name`` is its
    #: label everywhere else ("Claude Sonnet 5.6 (subscription)"). Absent with ``section``.
    menu_name: str | None = None


class ModelSectionResponse(BaseModel):
    """A local subscription's model menu section and its state (``services/llm/local_ai``)."""

    key: str
    title: str
    state: str  # ready | logged_out | limited | unavailable
    message: str | None = None
    resets_at: str | None = None
    #: How its models are reached: ``bridge`` (a subscription's CLI) or ``ollama`` (an Ollama server).
    transport: str = "bridge"


class ModeResponse(ReferenceItemResponse):
    """Schema for mode items with admin-only gating flag."""

    admin_only: bool = False


class AllReferencesResponse(BaseModel):
    """Schema for all reference data combined."""

    ai_models: list[AIModelResponse]
    modes: list[ModeResponse]
    post_types: list[ReferenceItemResponse]
    social_media_platforms: list[ReferenceItemResponse]
    translations: list[LanguageResponse]
    #: The model the chat composer opens on: Sonnet while Claude can serve,
    #: else ChatGPT 6.2 Sol (`services/llm/chat_default.py`); None with no enabled row.
    default_model_slug: str | None = None
    #: The local subscription sections, in menu order; absent whenever no subscription mode runs.
    model_sections: list[ModelSectionResponse] = Field(default_factory=list)

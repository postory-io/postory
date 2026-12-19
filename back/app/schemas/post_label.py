"""Post labels: the web's request and response shapes."""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.post_label import (
    DEFAULT_LABEL_COLOR,
    LABEL_COLORS,
    MAX_LABEL_NAME_CHARS,
    MAX_LABELS_PER_POST,
)

#: One of ``models/post_label.LABEL_COLORS``, published as an enum.
LabelColor = Literal[LABEL_COLORS]  # type: ignore[valid-type]


class PostLabelResponse(BaseModel):
    """A label as a post and the label list carry it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    color: LabelColor

    @field_validator("color", mode="before")
    @classmethod
    def _palette_color(cls, value):
        """A stored colour outside the palette (a row written around the
        service, a token since retired) reads as the default — every list
        carrying labels would 500 on it otherwise."""
        return value if value in LABEL_COLORS else DEFAULT_LABEL_COLOR


class PostLabelListResponse(BaseModel):
    """The user's labels by name, and the palette a label may take: every
    token (``LABEL_COLORS``, in picker order) and the one a new label gets."""

    labels: list[PostLabelResponse]
    colors: list[LabelColor]
    default_color: LabelColor


class CreatePostLabelRequest(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_LABEL_NAME_CHARS)
    #: Omitted: ``DEFAULT_LABEL_COLOR``.
    color: Optional[LabelColor] = None


class UpdatePostLabelRequest(BaseModel):
    """Only what is sent changes."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=MAX_LABEL_NAME_CHARS)
    color: Optional[LabelColor] = None


class SetPostLabelsRequest(BaseModel):
    """The post's whole label set; ``[]`` removes every label."""

    label_ids: list[uuid.UUID] = Field(max_length=MAX_LABELS_PER_POST)


class PostLabelsResponse(BaseModel):
    """A post's labels after a change, by name."""

    post_id: uuid.UUID
    labels: list[PostLabelResponse]


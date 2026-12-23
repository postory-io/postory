"""A photo on a background: the settings every surface takes, and what a framed image was made from."""

from __future__ import annotations

import uuid
from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.media_library import MediaAssetResponse
from app.services.backdrops.geometry import CORNERS_MAX, PADDING_MAX, Shadow, Shape
from app.services.backdrops.presets import PresetName


class BackdropSettings(BaseModel):
    """Every field may be left out: on an image already on a background it keeps its present value, on any
    other the default stands (``shape`` auto, ``padding`` 8, ``corners`` 4, ``shadow`` soft)."""

    background: Optional[str] = Field(default=None, min_length=1, max_length=100, description=(
        "What goes behind the image: an element's slug or id, a library image's id, or a ready-made one, "
        "preset:<name>. \"none\" takes the background off and answers the original image. Required unless the "
        "image already has one."))
    shape: Optional[Shape] = Field(default=None, description=(
        "The result's shape: auto (equal margins around the image), background (the background's own shape, never "
        "cropped), or a ratio."))
    padding: Optional[int] = Field(default=None, ge=0, le=PADDING_MAX, description=(
        "The margin around the image, in percent of the result's short side."))
    corners: Optional[int] = Field(default=None, ge=0, le=CORNERS_MAX, description=(
        "How round the image's corners are, in percent of its short side."))
    shadow: Optional[Shadow] = Field(default=None, description="The shadow under the image.")


class BackdropRequest(BackdropSettings):
    """``image_id``: a library image, an image on a post, or a chat photo of yours."""

    image_id: uuid.UUID


class BackdropImage(BaseModel):
    id: uuid.UUID
    url: str
    width: Optional[int] = None
    height: Optional[int] = None


class BackdropRecipe(BaseModel):
    """What a framed image was made with. ``background_url`` is None when its file was deleted."""

    preset: Optional[PresetName] = None
    background_id: Optional[uuid.UUID] = None
    background_url: Optional[str] = None
    shape: Shape
    padding: int
    corners: int
    shadow: Shadow


class BackdropState(BaseModel):
    """What the window opens with: the image a background goes behind (a framed image's original;
    None: it was deleted) and, for a framed image, its present background and settings."""

    original: Optional[BackdropImage] = None
    backdrop: Optional[BackdropRecipe] = None


class BackdropResult(MediaAssetResponse):
    """The framed image as a library file (with ``background`` "none": the original)."""

    backdrop: Optional[BackdropRecipe] = None


__all__ = ["BackdropImage", "BackdropRecipe", "BackdropRequest", "BackdropResult", "BackdropSettings", "BackdropState"]

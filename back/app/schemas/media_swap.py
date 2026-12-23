"""An attachment's picture replaced with a save (``services/posts/media_swap``)."""

import uuid

from pydantic import BaseModel


class MediaSwap(BaseModel):
    """The attachment ``media_id`` of the post shows the library image ``asset_id`` from this save on:
    its row, its place, its part and its alt text stay."""

    media_id: uuid.UUID
    asset_id: uuid.UUID

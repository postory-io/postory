"""A stored object's extension comes from its checked type (``services/media_types``)."""

import pytest

from app.services import support_media
from app.services.media_types import (
    ALLOWED_AUDIO_TYPES,
    ALLOWED_IMAGE_TYPES,
    ALLOWED_VIDEO_TYPES,
    extension_for,
)


@pytest.mark.parametrize("mime", sorted(ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES | ALLOWED_AUDIO_TYPES))
def test_every_type_an_upload_takes_has_its_extension(mime):
    assert extension_for(mime).isalnum() and extension_for(mime) != "bin"


def test_another_type_gets_a_plain_one():
    assert extension_for("text/html") == "bin" and extension_for("") == "bin"



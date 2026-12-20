"""File classification shared by post and support uploads; policies stay local."""

import re

from fastapi import HTTPException, status

MAX_MEDIA_PER_POST = 35

ALLOWED_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})
ALLOWED_VIDEO_TYPES = frozenset({"video/mp4", "video/quicktime"})
#: MP3, M4A, WAV and OGG/Opus, under each name a browser or a server gives them.
ALLOWED_AUDIO_TYPES = frozenset({
    "audio/mpeg", "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/m4a", "audio/wav", "audio/x-wav",
    "audio/wave", "audio/vnd.wave", "audio/ogg", "audio/opus",
})
_EXTENSIONS = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
    "video/mp4": "mp4", "video/quicktime": "mov",
    "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/m4a": "m4a",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav", "audio/vnd.wave": "wav",
    "audio/ogg": "ogg", "audio/opus": "opus",
}
#: The type a file's name says, for a client that names no type (``mime_for_name``).
_MIME_BY_EXTENSION = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "jfif": "image/jpeg", "png": "image/png", "webp": "image/webp",
    "gif": "image/gif", "mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/quicktime", "mp3": "audio/mpeg",
    "m4a": "audio/mp4", "wav": "audio/wav", "ogg": "audio/ogg", "oga": "audio/ogg", "opus": "audio/opus",
}
#: The end of a file name that is its extension: a media format's only, so "trip v2.5" and "Mr. Smith" are whole names.
#: The app shows the same split beside the field (``front/src/components/media/fileName.ts``).
_NAME_EXTENSION = re.compile(
    r"\.(?:jpe?g|jfif|png|webp|gif|heic|heif|avif|bmp|tiff?|mp4|m4v|mov|webm|avi|mkv|mp3|mpga|m4a|wav|ogg|oga|opus|aac|flac)$",
    re.IGNORECASE,
)
FILE_NAME_MAX = 255
#: One audio file's ceiling on every plan: Telegram's bot upload limit (Mastodon takes 99 MB).
MAX_AUDIO_SIZE = 50 * 1024 * 1024


def classify_media_type(mime_type: str) -> str:
    """``image``, ``video`` or ``audio``; any other type is refused (422)."""
    if mime_type in ALLOWED_IMAGE_TYPES:
        return "image"
    if mime_type in ALLOWED_VIDEO_TYPES:
        return "video"
    if mime_type in ALLOWED_AUDIO_TYPES:
        return "audio"
    raise unsupported_type(mime_type)


def mime_for_name(file_name: str) -> str | None:
    """The type ``file_name``'s extension says, when it is one an upload takes; else None."""
    return _MIME_BY_EXTENSION.get(file_name.rpartition(".")[2].strip().lower()) if "." in file_name else None


def unsupported_type(mime_type: str) -> HTTPException:
    """The refusal of a file type an upload does not take (a support upload
    refuses audio with it too)."""
    from app.services import media_upload_events as upload_events

    return upload_events.tag_refusal(HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=f"Unsupported file type: {mime_type}",
    ), upload_events.UNSUPPORTED_TYPE)


def renamed_file(current: str, name: str) -> str:
    """``current`` called ``name``, its extension kept as it is ("…").
    A media extension ``name`` carries is dropped, this file's or another ("x.jpeg" on a .jpg is "x.jpg");
    a file with none gets none. ValueError: no name left."""
    found = _NAME_EXTENSION.search(current)
    extension = found.group(0) if found else ""
    stem = " ".join("".join(c if c.isprintable() else " " for c in name).split())
    stem = _NAME_EXTENSION.sub("", stem).rstrip()
    if not stem:
        raise ValueError("a file needs a name")
    return stem[: FILE_NAME_MAX - len(extension)].rstrip() + extension


def is_library_key(key: str) -> bool:
    """Only the asset deletion path owns objects in the canonical library namespace."""
    fields = key.split("/", 2)
    return len(fields) == 3 and fields[1] == "library"


def extension_for(mime_type: str) -> str:
    """A stored object's extension, by its checked type. Never taken from the user's
    file name: what follows its last dot is any text, quotes, slashes and line breaks
    too, and it would become part of a storage key and of a worker's temp file name."""
    return _EXTENSIONS.get(mime_type, "bin")

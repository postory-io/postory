"""Domain refusals raised by the chat-session services.

The routes (``routes/sessions.py``, ``sessions_chat.py``, ``sessions_posts.py``)
map each one to its ``HTTPException``. The English ``detail`` literal stays at
that ``HTTPException`` call in the route on purpose:
``tests/unit/contract/test_server_strings.py`` registers prose only there, so
moving the text into these classes would silently drop it from the fixture.
"""


class SessionServiceError(Exception):
    """Base for every refusal below."""


class ModeNotAllowed(SessionServiceError):
    """The chat mode is ``admin_only`` and the caller is not an admin (403)."""


class ChatLimitReached(SessionServiceError):
    """The user already runs ``CHAT_MAX_CONCURRENT`` chats (409)."""


class TurnQueueBusy(ChatLimitReached):
    """The platform's turn queue is full, or a rollback drains it (``turn_queue.TurnQueueFull``):
    refused with the chat limit's own busy answer, nothing written."""


class ChatAlreadyGenerating(SessionServiceError):
    """This session already has a task in flight (409)."""


class EditSaveInProgress(SessionServiceError):
    """A Studio edit still owns the session, so a new run must wait (409)."""


class SessionPostNotFound(SessionServiceError):
    """The post id is not among the session's active posts (404)."""


class PostNotSelectable(SessionServiceError):
    """The post id to select is not a live post on the session's board — archived or unknown (409)."""


class RecreateNeedsOnePost(SessionServiceError):
    """A Recreate button's turn (intent ``recreate``) while several posts are selected (409): that intent with no
    single post selected replaces the whole board, so it is refused before anything is archived or billed —
    the page sends "Recreate posts 1 and 3" as words instead (an older tab, a race)."""


class ArchivedPostNotFound(SessionServiceError):
    """The post id is not among the session's archived posts (404)."""


class ShadowDeliveryPending(SessionServiceError):
    """An active publish or schedule still references this shadow post (409). ``code``: the
    calendar's refusal code when it gave one (``publishing_now``: a delivery is out right now)."""

    def __init__(self, code: str | None = None):
        super().__init__(code)
        self.code = code


class AccountNotFound(SessionServiceError):
    """``social_connection_id`` is not an account the caller owns (404)."""


class GhostThreadRefused(SessionServiceError):
    """A ghost post was given more than one part (400)."""


class ThreadPlatformRefused(SessionServiceError):
    """A multipart post targets a platform that cannot thread (400)."""

    def __init__(self, platform: str | None = None):
        super().__init__(platform)
        self.platform = platform


class VariantAccountsInvalid(SessionServiceError):
    """A variant-override key is not a UUID (400)."""


class VariantAccountsUnavailable(SessionServiceError):
    """A variant-override key is not an account the caller owns (400)."""


class PartsOverrideInvalid(SessionServiceError):
    """``merge_parts_overrides`` refused the overrides; ``str(self)`` is its message (400)."""


class VersionAlreadySent(SessionServiceError):
    """An own-text change for an account the card already went out to (or is going out to) (409)."""


class PartsTooManyToFit(SessionServiceError):
    """Splitting the post to fit its account would pass the thread's part maximum (400)."""


class ShadowSyncFailed(SessionServiceError):
    """The shadow DB post could not be updated; nothing was written (500)."""


# The line a failed chat turn shows when nothing more specific is known. A plain
# string, not a refusal class: the Celery task, the runner and the task poll all
# need it, and this module is the one of the three that imports nothing.
GENERIC_POST_ERROR = "Something went wrong while generating your post. Please try again."


def generic_turn_error() -> str:
    """The generic failure line of a chat turn."""
    return GENERIC_POST_ERROR

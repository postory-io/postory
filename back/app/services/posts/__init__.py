"""Draft service layer — the code the web routes and the MCP tools share.

``api/routes/posts.py`` was 1,846 lines of route decorators wrapped around the
real logic, so an agent surface could only reach it by calling our own HTTP API.
Everything that is not an HTTP concern lives here now; the routes keep
underscore aliases for the moved helpers so their importers and monkeypatchers
are unchanged.

| module | holds |
|---|---|
| ``parts`` | the thread part list and per-part media re-homing |
| ``ownership`` | which accounts a write may name |
| ``guards`` | ``refuse_if_mid_publish`` |
| ``archive`` | ``archive_post`` — the web's Move to Archive and MCP ``archive_draft``; ``return_to_draft`` — Restore / Back to Draft and MCP ``restore_draft`` |
| ``serialize`` | the web shape and the agent shape |
| ``crud`` / ``update`` / ``listing`` | create, read, delete · save · the list query |
| ``duplicate`` | copy a post into a fresh draft (the web's Duplicate and MCP ``duplicate_draft``) |
| ``validation`` | ``validate_draft`` (non-blocking) |
"""

from .archive import ARCHIVE_CANCELS_STATUSES, archive_post, return_to_draft
from .crud import CREATED_VIA, CreatedPost, create_post, delete_post, get_post
from .duplicate import DuplicatedPost, duplicate_post
from .guards import refuse_if_mid_publish
from .listing import PostPage, list_posts, not_a_reply
from .ownership import (
    keep_owned_variants,
    load_connection,
    prune_dead_variant_keys,
    resolve_variant_ids,
)
from .parts import (
    apply_thread_parts,
    resolve_thread_parts,
    strings_to_parts,
    sync_shadow_thread_text,
)
from .serialize import (
    load_delivered_connection_ids,
    load_platform_deleted_connection_ids,
    load_publishing_connection_ids,
    post_to_mcp_dict,
    post_to_response,
)
from .update import update_post

# ``Issue`` is ``post_delivery_validation``'s — re-exported through here (via
# ``validation``, which already binds it) so a consumer of the draft shape
# imports the validation vocabulary from one place.
from .validation import DraftValidation, DraftWarning, Issue, validate_draft

__all__ = [
    "ARCHIVE_CANCELS_STATUSES",
    "CREATED_VIA",
    "CreatedPost",
    "DraftValidation",
    "DraftWarning",
    "Issue",
    "DuplicatedPost",
    "PostPage",
    "apply_thread_parts",
    "archive_post",
    "return_to_draft",
    "create_post",
    "delete_post",
    "duplicate_post",
    "get_post",
    "keep_owned_variants",
    "list_posts",
    "not_a_reply",
    "load_connection",
    "load_delivered_connection_ids",
    "load_platform_deleted_connection_ids",
    "load_publishing_connection_ids",
    "post_to_mcp_dict",
    "post_to_response",
    "prune_dead_variant_keys",
    "refuse_if_mid_publish",
    "resolve_thread_parts",
    "resolve_variant_ids",
    "strings_to_parts",
    "sync_shadow_thread_text",
    "update_post",
    "validate_draft",
]

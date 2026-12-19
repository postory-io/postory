from types import SimpleNamespace
from uuid import uuid4

from app.schemas.post import CreatePostRequest, UpdatePostRequest
from app.schemas.session import UpdateSessionPostRequest
from app.services.post_variants import (
    effective_connection_settings,
    effective_post_content,
    merge_content_overrides,
)


def test_effective_content_uses_account_override_and_falls_back():
    first = uuid4()
    second = uuid4()
    post = SimpleNamespace(
        content="Shared copy",
        per_connection_settings={
            str(first): {"content_override": "X-specific copy"},
        },
    )

    assert effective_post_content(post, first) == "X-specific copy"
    assert effective_post_content(post, second) == "Shared copy"


def test_merge_preserves_platform_settings_and_resets_inheritance():
    connection_id = uuid4()
    existing = {
        str(connection_id): {
            "content_override": "Old copy",
            "community_id": "123",
        }
    }

    customized = merge_content_overrides(
        existing,
        {connection_id: "  New copy  "},
        canonical_content="Shared copy",
    )
    assert customized[str(connection_id)] == {
        "content_override": "New copy",
        "community_id": "123",
    }

    reset = merge_content_overrides(
        customized,
        {connection_id: None},
        canonical_content="Shared copy",
    )
    assert reset[str(connection_id)] == {"community_id": "123"}


def test_platform_settings_do_not_leak_from_primary_to_other_account():
    primary = uuid4()
    other = uuid4()
    post = SimpleNamespace(
        social_connection_id=primary,
        topic_tag="Primary topic",
        community_id="primary-community",
        share_with_followers=False,
        is_ghost=True,
        per_connection_settings={
            str(other): {"topic_tag": "Other topic"},
        },
    )

    primary_settings = effective_connection_settings(post, primary)
    other_settings = effective_connection_settings(post, other)

    assert primary_settings == {
        "topic_tag": "Primary topic",
        "community_id": "primary-community",
        "share_with_followers": False,
        "is_ghost": True,
    }
    assert other_settings == {
        "topic_tag": "Other topic",
        "community_id": None,
        "share_with_followers": True,
        "is_ghost": False,
    }


def test_post_schemas_accept_create_and_update_override_maps():
    connection_id = uuid4()
    create = CreatePostRequest(
        content="Shared",
        connection_content_overrides={str(connection_id): "Custom"},
    )
    update = UpdatePostRequest(
        connection_content_overrides={str(connection_id): None},
    )

    assert create.connection_content_overrides[connection_id] == "Custom"
    assert update.connection_content_overrides == {connection_id: None}


def test_session_post_schema_accepts_override_maps():
    connection_id = uuid4()
    update = UpdateSessionPostRequest(
        post="Shared",
        connection_content_overrides={str(connection_id): "Chat-specific copy"},
    )

    assert update.connection_content_overrides == {
        str(connection_id): "Chat-specific copy"
    }

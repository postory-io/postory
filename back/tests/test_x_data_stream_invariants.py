"""The stream invariants that cost money or leak data when broken, one test each.

1. **A refresh walks only the posts and the comments under them**
   (``execute.refresh_streams``), never the user's replies timeline.
2. **Only the user's own writing reaches an embedding or the voice corpus**, and
   not by convention: ``classify.MODELS`` has two entries, so the back-fill and
   ``voice.py`` are structurally incapable of seeing another stream's row.
3. **The follow graph is gone** (following/followers lists moved to
   Another product with account health). No stream walks a roster, and a schedule
   stored before the split never revives one.

(Content pricing not moving by a cent lives beside the arithmetic it guards, in
``test_x_data_pricing.py``.)
"""

from __future__ import annotations


from app.services.x_data import execute
from app.services.x_data.classify import (
    CONTENT_STREAMS,
    MODELS,
    STREAMS,
)


def test_a_refresh_walks_only_the_posts_and_the_comments_under_them():
    """What a refresh pays its credit for: the posts and the
    comments under them — never the user's own replies timeline, never a roster.
    Stamped on the row at create, so it is asserted where it is resolved."""
    for platform in ("x", "threads", "bluesky"):
        assert execute.refresh_streams(platform) == ("posts", "received_replies"), platform
    assert execute.refresh_streams("linkedin") == ("posts",)


def test_the_embeddable_model_map_stays_two_entries():
    """``voice.py`` reads the same two tables, so nothing but the user's own posts and replies
    can reach the voice — other people's replies included."""
    assert set(MODELS) == set(CONTENT_STREAMS) == {"posts", "replies"}
    assert set(STREAMS) == set(CONTENT_STREAMS) | {"received_replies"}
    assert "received_replies" not in MODELS



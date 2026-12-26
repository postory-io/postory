"""What an empty X posts walk means: X's own "not viewable" answer, and an account that never posted."""

from app.services import x_connector_read as read

#: The stop reason for X's own "this account is not viewable" answer — shared by
#: ``x_data.pages`` and ``x_data.received_fetch``.
USER_UNAVAILABLE = read.USER_UNAVAILABLE


def never_posted_empty_fetch(
    status, *, profile_status, tweet_count, has_stored_posts
) -> bool:
    """A failed/partial empty walk of an account that has simply never posted.

    When this refresh's own /2/users says the account has 0 posts and none are
    stored, an empty walk is the account's true state whatever stopped it (X's
    unavailable answer to an empty timeline, or an error). Only a profile fetched
    fresh by this refresh counts (a stored count may predate posts); an unknown
    count (None), a count above 0 or stored posts (an account that deleted
    everything) keep the failure.
    """
    return (
        status in {"failed", "partial"}
        and profile_status == "fresh"
        and tweet_count == 0
        and not has_stored_posts
    )

"""Which library files a framed image needs: one SQL condition for every reader (as ``element_files``).

A framed image goes back to its original, and changes its margins on the background it has, only while
both files are there: no automatic cleanup takes them as long as it lives (``media_retention``'s
periods, ``plan_limits.storage``'s room). Models only: the media services import it.
"""

from __future__ import annotations

from sqlalchemy import Text, cast, or_, select
from sqlalchemy.orm import aliased

from app.models.media_asset import MediaAsset


def held_by_backdrop():
    """SQL, per ``MediaAsset`` row: a live framed image of its owner was made from the file."""
    framed = aliased(MediaAsset)
    return select(framed.id).where(
        framed.user_id == MediaAsset.user_id, framed.made_from.is_not(None), framed.deleted_at.is_(None),
        or_(framed.made_from["original"].astext == cast(MediaAsset.id, Text),
            framed.made_from["background"]["asset"].astext == cast(MediaAsset.id, Text)),
    ).correlate(MediaAsset).exists()

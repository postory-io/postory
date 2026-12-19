"""The plan catalogue of the open edition: one plan with everything, at no price.

Nothing is sold here. An AI call is billed by its own provider to the keys in this
install's settings; every price below is 0 because no credit is counted. The names are
the ones the product's code reads in every edition; a hosted edition lays its own
catalogue over this file (``app/edition.py``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Optional


class PlanTier(str, Enum):
    FREE = "free"
    TRIAL = "trial"


CREDIT_COST_CHAT = 0.0
CREDIT_COST_FIRST_POST = 0.0
CREDIT_COST_MORE_POST = 0.0
CREDIT_COST_LINK = 0.0
CREDIT_COST_WEB_SEARCH = 0.0
CREDIT_COST_PHOTO_READ = 0.0
CREDIT_COST_POST_ASSISTANT = 0.0
CREDIT_COST_NETWORK_VERSION = 0.0
CREDIT_COST_CHANNEL_REFRESH = 0.0
CREDIT_COST_VOICE_REFRESH = 0.0
CREDIT_COST_PUBLISH = 0.0
CREDIT_COST_X_ROOT_LINK_SURCHARGE = 0.0
CREDIT_COST_X_OVERAGE = 0.0
#: (a video up to this many seconds, its price). A longer video is not read.
CREDIT_COST_YOUTUBE_BANDS = ((60 * 60, 0.0),)
YOUTUBE_MAX_SECONDS = CREDIT_COST_YOUTUBE_BANDS[-1][0]
#: The same for an uploaded video.
CREDIT_COST_VIDEO_BANDS = ((60 * 60, 0.0),)
VIDEO_READ_MAX_SECONDS = CREDIT_COST_VIDEO_BANDS[-1][0]
EXTRA_CREDITS_PER_DOLLAR = 0

#: How many items one request to the X data provider asks for.
X_DATA_PAGE_SIZE = 20

TRIAL_DAYS = 0
TRIAL_CREDITS = 0
TRIAL_X_POSTS = 0
TRIAL_MAX_IMAGES = 0
TRIAL_IMAGE_MAX_CREDITS = 0
TRIAL_MAX_VIDEOS = 0
TRIAL_VIDEO_MAX_CREDITS = 0

FEATURE_VOICE_MATCHED = "voice_matched"
FEATURE_CONTENT_CALENDAR = "content_calendar"
FEATURE_ACCOUNT_ANALYZER = "account_analyzer"
FEATURE_VIDEO_EDITING = "video_editing"
FEATURE_REPEAT_POSTS = "repeat_posts"
FEATURE_AUTO_PLUGS = "auto_plugs"
FEATURE_CLIENT_APPROVAL = "client_approval"

PLAN_FEATURE_NAMES = {
    FEATURE_VIDEO_EDITING: "AI video editing and upscaling",
    FEATURE_REPEAT_POSTS: "Repeat posts",
    FEATURE_AUTO_PLUGS: "Auto-plugs",
    FEATURE_CLIENT_APPROVAL: "Client approval",
}


@dataclass(frozen=True)
class PlanDefinition:
    """``None`` is unlimited for every number."""

    slug: str
    name: str
    monthly_credits: Optional[int] = None
    max_social_accounts: Optional[int] = None
    max_video_bytes: Optional[int] = None
    max_library_bytes: Optional[int] = None
    daily_upload_bytes: Optional[int] = None
    publish_credit_cost: float = 0.0
    x_posts_per_period: Optional[int] = None
    feature_flags: dict[str, bool] = field(default_factory=dict)


_PLAN = PlanDefinition(
    slug=PlanTier.FREE.value,
    name="Self-hosted",
    max_video_bytes=4 * 1024 * 1024 * 1024,
    feature_flags={
        flag: True for flag in (
            FEATURE_VOICE_MATCHED, FEATURE_CONTENT_CALENDAR, FEATURE_ACCOUNT_ANALYZER, *PLAN_FEATURE_NAMES,
        )
    },
)


def get_plan(slug: Optional[str]) -> PlanDefinition:
    return _PLAN


def all_plans() -> list[PlanDefinition]:
    return [_PLAN]


def paid_plans() -> list[PlanDefinition]:
    return []


def is_paid_plan(slug: Optional[str]) -> bool:
    return False


#: A turn's parts done on a local subscription (``turn_credits.parts_of``), kept on its row.
SUBSCRIPTION_PART = "subscription"


def video_price(seconds: float) -> float:
    """What reading an uploaded video this long costs."""
    return 0.0


def turn_price(parts: Optional[Mapping[str, Any]] = None) -> dict[str, float]:
    """A chat turn's credits by part, only the parts that cost: none."""
    return {}


def turn_total(parts: Optional[Mapping[str, Any]] = None) -> float:
    return 0.0


def credit_costs() -> dict:
    """What each act costs, for the API clients that read it."""
    return {
        "chat": CREDIT_COST_CHAT,
        "first_post": CREDIT_COST_FIRST_POST,
        "more_post": CREDIT_COST_MORE_POST,
        "link": CREDIT_COST_LINK,
        "web_search": CREDIT_COST_WEB_SEARCH,
        "photo_read": CREDIT_COST_PHOTO_READ,
        "youtube_bands": [
            {"max_minutes": seconds // 60, "credits": price} for seconds, price in CREDIT_COST_YOUTUBE_BANDS
        ],
        "video_bands": [
            {"max_minutes": seconds // 60, "credits": price} for seconds, price in CREDIT_COST_VIDEO_BANDS
        ],
        "post_assistant": CREDIT_COST_POST_ASSISTANT,
        "network_version": CREDIT_COST_NETWORK_VERSION,
        "channel_refresh": CREDIT_COST_CHANNEL_REFRESH,
        "voice_refresh": CREDIT_COST_VOICE_REFRESH,
        "publish": CREDIT_COST_PUBLISH,
    }

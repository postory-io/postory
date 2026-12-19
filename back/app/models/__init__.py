from app.models.agent_request import AgentRequest
from app.models.assistant_request import AssistantRequest
from app.models.assistant_edit_log import AssistantEditLog
from app.models.email_log import EmailLog
from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.email_preference_change import EmailPreferenceChange
from app.models.email_suppression import EmailSuppression
from app.models.feed import FeedEntry, FeedSource
from app.models.image_generation import ImageGeneration
from app.models.studio_deletion import StudioDeletion
from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.models.post import Post
from app.models.post_generation import PostGeneration, PostGenerationPost
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.models.install_owner import InstallOwner
from app.models.language import Language
from app.models.llm_provider_state import LlmProviderState
from app.models.metric_day import AccountMetricDay, PostMetricDay
from app.models.api_key import ApiKey
from app.models.mcp_oauth import (
    McpAuditEvent,
    McpCallLog,
    McpOAuthClient,
    McpOAuthGrant,
    McpOAuthRefreshToken,
)
from app.models.element import Element
from app.models.tool_connector import (
    ToolConnection,
    ToolConnectorCall,
    ToolConnectorEvent,
    ToolConnectorPendingCall,
    ToolConnectorOAuthClient,
)
from app.models.chat_attachment import ChatAttachment
from app.models.chat_share_link import ChatShareLink
from app.models.mastodon_app import MastodonApp
from app.models.media_asset import MediaAsset, MediaObjectRetirement
from app.models.media_video_note import MediaVideoNote
from app.models.media_folder import MediaFolder
from app.models.notification import Notification
from app.models.platform_deletion import PlatformDeletion
from app.models.post_plug_run import PostPlugRun
from app.models.post_label import PostLabel, PostLabelLink
from app.models.post_review import PostReviewComment, PostReviewRequest
from app.models.post_set import PostSet
from app.models.post_share_link import PostShareLink
from app.models.publish_task import PublishTask
from app.models.reference import AIModel, Mode, PostStyle, SocialMediaPlatform
from app.models.scheduled_post import ScheduledPost
from app.models.skill import Skill
from app.models.social_connection import SocialConnection
from app.models.sync import CloudLink, SyncAlias, SyncChange, SyncJournal
from app.models.task_heartbeat import TaskHeartbeat
from app.models.telegram_connection import TelegramConnection
from app.models.telegram_link_token import TelegramLinkToken
from app.models.user import User
from app.models.video_generation import VideoGeneration
from app.models.webhook import WebhookDelivery, WebhookEndpoint, WebhookEvent
from app.models.x_import import XImportedPost, XImportedReply, XImportRun
from app.models.x_received_reply import XReceivedReply, XReplyAnchor

from app.models import edition
from app.models.edition import *  # noqa: F403 — the edition's own tables

__all__ = [
    *edition.__all__,
    "AgentRequest",
    "AssistantRequest",
    "EmailLog",
    "EmailPreferenceChange",
    "EmailSuppression",
    "EmailNotificationPreferences",
    "FeedEntry",
    "FeedSource",
    "ImageGeneration",
    "StudioDeletion",
    "ChatAttachment",
    "ChatShareLink",
    "MastodonApp",
    "MediaAsset",
    "MediaObjectRetirement",
    "MediaVideoNote",
    "MediaFolder",
    "Notification",
    "PlatformDeletion",
    "PostPlugRun",
    "PostLabel",
    "PostLabelLink",
    "PostReviewComment",
    "PostReviewRequest",
    "PostSet",
    "PostShareLink",
    "User",
    "VideoGeneration",
    "Post",
    "PostGeneration",
    "PostGenerationPost",
    "PostMedia",
    "PostSegment",
    "Element",
    "ToolConnection",
    "ToolConnectorCall",
    "ToolConnectorEvent",
    "ToolConnectorPendingCall",
    "ToolConnectorOAuthClient",
    "Skill",
    "PublishTask",
    "ConnectionPublishPrefs",
    "ScheduledPost",
    "SocialConnection",
    "CloudLink",
    "SyncAlias",
    "SyncChange",
    "SyncJournal",
    "TaskHeartbeat",
    "TelegramConnection",
    "TelegramLinkToken",
    "AIModel",
    "Mode",
    "PostStyle",
    "SocialMediaPlatform",
    "Language",
    "LlmProviderState",
    "XImportRun",
    "ApiKey",
    "McpAuditEvent",
    "McpCallLog",
    "McpOAuthClient",
    "McpOAuthGrant",
    "McpOAuthRefreshToken",
    "XImportedPost",
    "PostMetricDay",
    "AccountMetricDay",
    "XImportedReply",
    "WebhookDelivery",
    "WebhookEndpoint",
    "WebhookEvent",
    "XReceivedReply",
    "XReplyAnchor",
]

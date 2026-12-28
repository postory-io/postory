"""The connector catalog: the outside services a user can connect in one click.

Each server here, probed live, answers
an unauthenticated ``initialize`` with 401 + ``resource_metadata``, publishes
protected-resource and authorization-server metadata with PKCE S256, and accepts
dynamic client registration. ``registration`` is our order of preference at that
server; discovery decides what is actually used. A custom MCP URL is not in the
catalog (slug ``custom``). An entry with ``auth="api_key"`` connects with the key the
user pastes; one whose ``server_url`` is a bridge's (``bridges``) is served by Postory.
"""

from __future__ import annotations

from dataclasses import dataclass

CUSTOM = "custom"


@dataclass(frozen=True)
class CatalogEntry:
    slug: str
    name: str
    #: One line for a creator: what the agent can do with it.
    description: str
    server_url: str
    #: The logo's key in the front's icon set.
    logo: str
    #: Registration routes the server offers, in our order of preference.
    registration: tuple[str, ...]
    notes: str = ""
    #: Tool-name globs that start ``off`` on a first connect (the user turns any on in Settings): a server
    #: whose tools pass the chat's per-turn cap lists the ones a creator needs past it (ElevenLabs: 202
    #: voice-agent tools ahead of its 55 creative ones; the chat sees the first 40 on).
    off_by_default: tuple[str, ...] = ()
    #: ``oauth`` (the server's sign-in) or ``api_key`` (the user pastes a key from ``key_url``).
    auth: str = "oauth"
    key_url: str = ""
    #: A service of Postory's own makers: a release that changes its tools is taken as it comes, with no review by the
    #: user (a tool that writes still asks, ``snapshot.approved``). Any other server's change waits for the user.
    own_service: bool = False
    #: Its answers' ``image`` items are files the user made or keeps, saved to Media; False: they are what the tool
    #: looked at (a stranger's post, a video's stills), never the user's files unless asked for by their link.
    saves_images: bool = True
    #: Our own service's card, drawn in the chat as in Claude (``widgets``): the key of a result's ``_meta`` it reads.
    widget_key: str = ""


#: The connector that reads public social media: what the chat offers when a request needs it (``agent_v2.prompt``).
SOCIAL_READER = "socialscraper"

CATALOG: tuple[CatalogEntry, ...] = (
    CatalogEntry(
        SOCIAL_READER, "Social Scraper", "Search social media and read public posts, comments, profiles and videos on 17 networks.",
        "https://api.socialscraper.ai/mcp", "socialscraper", ("dcr",),
        "Each read spends the user's Social Scraper credits.",
        own_service=True, saves_images=False, widget_key="socialscraper/media",
    ),
    CatalogEntry(
        "notion", "Notion", "Turn your notes, docs and content calendars into posts.",
        "https://mcp.notion.com/mcp", "notion", ("cimd", "dcr"),
        "Refresh token is single-use: a reuse revokes the grant.",
    ),
    CatalogEntry(
        "canva", "Canva", "Find your designs and brand assets for a post.",
        "https://mcp.canva.com/mcp", "canva", ("cimd", "dcr"),
    ),
    CatalogEntry(
        "airtable", "Airtable", "Read your content plans and idea bases.",
        "https://mcp.airtable.com/mcp", "airtable", ("cimd", "dcr"),
        "The protected resource is the host root.",
    ),
    CatalogEntry(
        "miro", "Miro", "Pull ideas and notes from your boards.",
        "https://mcp.miro.com/", "miro", ("dcr",),
    ),
    CatalogEntry(
        "trello", "Trello", "Work from the cards on your content boards.",
        "https://mcp.trello.com/v1", "trello", ("cimd", "dcr"),
        "Official, by Atlassian. Archive only, no delete.",
    ),
    CatalogEntry(
        "beehiiv", "beehiiv", "Repurpose your newsletter posts for social.",
        "https://mcp.beehiiv.com/mcp", "beehiiv", ("dcr",),
    ),
    CatalogEntry(
        "descript", "Descript", "Use your video and podcast transcripts in posts.",
        "https://api.descript.com/v2/mcp", "descript", ("cimd", "dcr"),
        "Access tokens last about 8 hours: expect Reconnect.",
    ),
    CatalogEntry(
        "zapier", "Zapier", "Reach the apps you automate with Zapier.",
        "https://mcp.zapier.com/api/v1/connect", "zapier", ("dcr",),
        "Every call costs the user 2 Zapier tasks.",
    ),
    # Live-probed the same way: a real DCR with the production redirect answered 201
    # (ClickUp 200).
    CatalogEntry(
        "higgsfield", "Higgsfield", "Use the AI images and videos you made in Higgsfield.",
        "https://mcp.higgsfield.ai/mcp", "higgsfield", ("cimd", "dcr"),
        "New generations spend the user's Higgsfield credits; files live in their Higgsfield Assets.",
    ),
    CatalogEntry(
        "heygen", "HeyGen", "Use your AI avatar videos in posts.",
        "https://mcp.heygen.com/mcp/v1/", "heygen", ("cimd", "dcr"),
        "Its OAuth needs a paid HeyGen plan.",
        # 155 tools, the video ones past the first 40 (12-27: the chat never saw create_video_from_avatar or get_video
        # and failed on create_video_batch): on stay the avatars, voices, the video makers, the video agent,
        # translation, templates and credits — 36.
        off_by_default=(
            "*asset*", "search_audio_sounds", "*music*", "create_digital_twin", "create_photo_avatar",
            "create_prompt_avatar", "update_avatar_*", "delete_*", "create_avatar_consent", "*look_pack*",
            "*template_looks", "list_look_templates", "*look_remix", "*background_removal", "*video_batch", "bulk_*",
            "*brand_*", "*filler_word*", "*folder", "*image_upscale", "create_image", "get_image", "get_image_models",
            "*lipsync*", "design_voice", "clone_voice", "create_professional_voice", "convert_speech", "create_speech*",
            "create_video_remix", "create_conversation_video", "create_template", "update_template",
            "set_template_variables", "list_video_agent_sessions", "get_video_agent_resource",
            "*video_translation_batch", "update_video_translation", "list_video_translations", "*video_upscale",
            "get_video_scenes", "sandbox_exec", "create_3d_previs", "submit_feedback", "*social*", "get_publish_fields",
            "describe_task", "*project*", "*subscription*", "get_credit_history", "get_avatar_creation_status",
        ),
    ),
    CatalogEntry(
        "suno", "Suno", "Use the songs and tracks you made in Suno.",
        "https://api.suno.com/mcp", "suno", ("dcr",),
        "MCP in beta; new songs spend the user's Suno credits.",
    ),
    CatalogEntry(
        "elevenlabs", "ElevenLabs", "Use your voiceovers and the audio, images and video you made in ElevenLabs.",
        "https://api.elevenlabs.io/v1/mcp", "elevenlabs", ("cimd",),
        "No DCR: CIMD only (the client document this server publishes). New generations spend the user's ElevenLabs credits.",
        off_by_default=(
            "agents_*", "creative_*brand_kit*", "creative_*view_state", "creative_*sandbox*",
            "creative_*_app", "creative_search_apps", "creative_get_app_run",
        ),
    ),
    # Added 12-09 ("…"): no hosted MCP, so
    # Postory serves its tools over MiniMax's REST API with the user's key (bridges/minimax.py).
    CatalogEntry(
        "minimax", "MiniMax", "Use your MiniMax voices, videos and files, and make speech with your voices.",
        "https://api.minimax.io", "minimax", (),
        "Served by Postory over MiniMax's API with the user's key (global platform.minimax.io keys). "
        "New generations spend the user's MiniMax balance.",
        auth="api_key", key_url="https://platform.minimax.io/console/keys",
    ),
    CatalogEntry(
        "make", "Make", "Run your Make scenarios and reach the apps they connect.",
        "https://mcp.make.com/v2", "make", ("dcr",),
        "Scenarios the user exposes become tools; runs spend Make operations.",
    ),
    CatalogEntry(
        "clickup", "ClickUp", "Work from the tasks and docs in your content plan.",
        "https://mcp.clickup.com/mcp", "clickup", ("cimd", "dcr"),
        "ClickUp names a vetted-client list: its consent page may refuse.",
    ),
    CatalogEntry(
        "monday", "monday.com", "Read your content calendars and boards.",
        "https://mcp.monday.com/mcp", "monday", ("cimd", "dcr"),
    ),
    CatalogEntry(
        "readwise", "Readwise", "Turn your saved articles and highlights into posts.",
        "https://mcp2.readwise.io/mcp", "readwise", ("dcr",),
    ),
    CatalogEntry(
        "wordpress", "WordPress.com", "Repurpose your blog posts for social.",
        "https://public-api.wordpress.com/wpcom/v2/mcp/v1", "wordpress", ("dcr",),
        "WordPress.com sites only, not self-hosted WordPress.",
    ),
    CatalogEntry(
        "webflow", "Webflow", "Repurpose your site's blog and CMS items.",
        "https://mcp.webflow.com/mcp", "webflow", ("dcr",),
    ),
    CatalogEntry(
        "wix", "Wix", "Repurpose your Wix site's blog posts.",
        "https://mcp.wix.com/mcp", "wix", ("dcr",),
    ),
    CatalogEntry(
        "granola", "Granola", "Turn your meeting notes into posts.",
        "https://mcp.granola.ai/mcp", "granola", ("cimd", "dcr"),
    ),
    CatalogEntry(
        "fireflies", "Fireflies", "Use your call and podcast transcripts in posts.",
        "https://api.fireflies.ai/mcp", "fireflies", ("cimd", "dcr"),
    ),
    CatalogEntry(
        "cloudinary", "Cloudinary", "Find the images and videos in your Cloudinary library.",
        "https://asset-management.mcp.cloudinary.com/mcp", "cloudinary", ("dcr",),
    ),
    CatalogEntry(
        "apify", "Apify", "Pull trends and posts from the web with your Apify scrapers.",
        "https://mcp.apify.com", "apify", ("cimd", "dcr"),
        "Each scraper run spends the user's Apify credits.",
    ),
)

_BY_SLUG = {entry.slug: entry for entry in CATALOG}


def entry(slug: str) -> CatalogEntry | None:
    return _BY_SLUG.get(slug)

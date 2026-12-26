"""The public API and the MCP server expose the same operations: the API has
everything the MCP server has, and the other way round.

This test is where that is written down. :data:`PARITY` is the one table of
operation ↔ MCP tool(s) ↔ ``/api/v1`` route(s); :data:`MCP_ONLY` and
:data:`REST_ONLY` are the only exceptions, each with its reason. It fails when

* a served MCP tool (``registry.TOOL_MANIFEST``) or a public ``/api/v1`` route
  (one naming its ``x-postory-operation``) is in no row and no exception — a
  new tool needs its route, a new route its tool, in the same change;
* a row lacks either side, or names a tool or route that no longer exists;
* a row's route runs an operation whose scope, authorisation class or rate
  bucket differs from its tool's — the same capability must cost and require
  the same on both transports (the guard, ``mcp/guard.py``, is shared).

Shapes may differ by transport (a REST route takes path ids and answers
problem+json; one route may split a tool's create/update modes), never the
capability. An exception is only an operation that cannot exist on a transport
or would be a privilege escalation there.

The third side is the Postory Agent's chat: the chat must do everything the
app does by hand, and a change ships to chat, MCP and API at once. :data:`CHAT` names,
per operation, the chat capabilities that do it; :data:`NOT_IN_CHAT` (cannot or
must not exist in chat) and :data:`CHAT_GAP` (should exist, does not yet: the
Postory Agent's backlog) are its exceptions, each with its reason;
:data:`CHAT_ONLY` the chat writes no operation carries. A chat capability is a
fact the agent is built from, read by :func:`_chat_capabilities`: a tool in
``agent_v2.workflow.CHAT_AGENT_TOOLS``, an ``apply_actions`` action kind or op
(``"schedule.move"``) or one of its fields (``"edit.remove_media"``) from the
typed batch in ``agent_v2/actions.py``, or a per-turn block
(``"turn:chat_accounts_line"``) that ``prompt.chat_agent_instruction`` builds.
It fails when a served MCP tool or ``/api/v1`` route's operation has no chat
side or exception, a row names a capability the chat does not serve, or a chat
write (an ``apply_actions`` kind or op) maps to no operation and no
``CHAT_ONLY`` entry.

What it cannot see: the chat side is agent v2 — every turn of a Home chat
and every turn after the first of a /studio project chat a card, feed item, AI
app or Customize began (that first turn, the generation, runs ``posts_wf``). Whether a mapped capability does the operation
as well as MCP does (every field, every network) is not checked. The manual app
(composer, Settings) is the fourth side, in ``test_manual_parity``: each of its
write routes maps to an operation here, a manual-only reason or a MANUAL_GAP;
its reads and a mapped route's fields are not compared.
"""

from __future__ import annotations

import pytest

from typing import get_args

from app.api.routes.v1 import OPERATION_KEY, public_routes
from app.api.v1_invoke import operation_spec
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.scopes import required_for

pytestmark = pytest.mark.unit

V1 = "/api/v1"


def _rows(**table: tuple[set[str], set[str]]) -> dict[str, tuple[frozenset[str], frozenset[str]]]:
    return {
        op: (frozenset(tools), frozenset(route.replace(" /", f" {V1}/", 1) for route in routes))
        for op, (tools, routes) in table.items()
    }


#: operation -> (MCP tools, ``/api/v1`` routes as "METHOD /path" under /api/v1).
PARITY = _rows(
    # Account and identity
    get_me=({"get_me"}, {"GET /me"}),
    # Which emails and Telegram alerts the user gets, Settings → Notifications; get_me reads them.
    update_notification_settings=({"update_notification_settings"}, {"PATCH /me/notifications"}),
    # Cancel or resume a credit renewal, library space or channels; get_me reads both.
    set_renewal=({"set_renewal"}, {"POST /me/renewals/{kind}"}),
    # A bug report, feature request or feedback to the Postory team, the app's Help menu.
    send_feedback=({"send_feedback"}, {"POST /feedback"}),
    list_accounts=({"list_accounts"}, {"GET /accounts"}),
    set_default_account=({"set_default_account"}, {"PUT /accounts/{connection_id}/default", "DELETE /accounts/default"}),
    get_posting_slots=({"get_posting_slots"}, {"GET /accounts/{connection_id}/slots"}),
    # An account's saved slots (times, on/off) and finisher, read and changed.
    get_publish_settings=({"get_publish_settings"}, {"GET /accounts/{connection_id}/publish-settings"}),
    update_publish_settings=({"update_publish_settings"}, {"PATCH /accounts/{connection_id}/publish-settings"}),
    # A post's repeat and Auto-plug, as the composer sets them.
    set_repeat=({"set_repeat"}, {"PUT /drafts/{post_id}/repeat", "DELETE /drafts/{post_id}/repeat"}),
    set_auto_plug=({"set_auto_plug"}, {"PUT /drafts/{post_id}/auto-plug"}),
    get_connect_link=({"get_connect_link"}, {"GET /networks/{network}/connect-link"}),
    get_platform_rules=({"get_platform_rules"}, {"GET /platforms/{platform}/rules"}),
    # The networks Postory posts to now, for an automation's pickers (the n8n node).
    list_networks=({"list_networks"}, {"GET /networks"}),
    # The site's public examples and their prompts, for an AI app to reuse.
    list_examples=({"list_examples"}, {"GET /examples"}),
    # A new choice of an account's own setting (a board), as the composer makes one.
    create_account_choice=({"create_account_choice"}, {"POST /accounts/{connection_id}/choices/{field}"}),
    search_mentions=({"search_mentions"}, {"GET /mentions"}),
    # Drafts
    list_drafts=({"list_drafts"}, {"GET /drafts"}),
    get_draft=({"get_draft"}, {"GET /drafts/{post_id}"}),
    # `POST /posts` runs create_draft, then its mode's operations, each its own guard pass.
    create_draft=({"create_draft"}, {"POST /drafts", "POST /posts"}),
    update_draft=({"update_draft"}, {"PATCH /drafts/{post_id}"}),
    archive_draft=({"archive_draft"}, {"POST /drafts/{post_id}/archive"}),
    restore_draft=({"restore_draft"}, {"POST /drafts/{post_id}/restore"}),
    duplicate_draft=({"duplicate_draft"}, {"POST /drafts/{post_id}/duplicate"}),
    # A post's two no-login links, the app's Share preview and Request approval.
    create_preview_link=({"create_preview_link"}, {"POST /drafts/{post_id}/preview-link"}),
    revoke_preview_link=({"revoke_preview_link"}, {"DELETE /drafts/{post_id}/preview-link"}),
    request_review=({"request_review"}, {"POST /drafts/{post_id}/review-request"}),
    revoke_review_link=({"revoke_review_link"}, {"DELETE /drafts/{post_id}/review-request"}),
    # Action `archive` runs this tool; `delete` the REST-only operation
    # `bulk_delete_drafts` (REST_ONLY below has the reason).
    bulk_drafts=({"bulk_drafts"}, {"POST /drafts/bulk"}),
    # AI post generation: what it takes and costs, a run, its result.
    list_generation_options=({"list_generation_options"}, {"GET /generation-options"}),
    # The models everything is made with when none is named.
    set_default_models=({"set_default_models"}, {"PATCH /generation-options/defaults"}),
    generate_post=({"generate_post"}, {"POST /generations"}),
    get_generation=({"get_generation"}, {"GET /generations/{generation_id}"}),
    # Post labels, the app's tags; `{label}` is the tools' `label`.
    list_labels=({"list_labels"}, {"GET /labels"}),
    save_label=({"save_label"}, {"POST /labels", "PATCH /labels/{label}"}),
    delete_label=({"delete_label"}, {"DELETE /labels/{label}"}),
    # Sets: saved starting points; POST /drafts and POST /posts take `set` (create_draft).
    list_sets=({"list_sets"}, {"GET /sets"}),
    save_set=({"save_set"}, {"POST /sets", "PATCH /sets/{set}"}),
    delete_set=({"delete_set"}, {"DELETE /sets/{set}"}),
    # Skills (saved instructions); `{skill}` is the tools' `skill`.
    list_skills=({"list_skills"}, {"GET /skills", "GET /skills/{skill}"}),
    save_skill=({"save_skill"}, {"POST /skills", "PATCH /skills/{skill}"}),
    delete_skill=({"delete_skill"}, {"DELETE /skills/{skill}"}),
    # elements; `{item}` is the tools' `item`.
    list_elements=({"list_elements"}, {"GET /elements", "GET /elements/{item}"}),
    save_element=({"save_element"}, {"POST /elements", "PATCH /elements/{item}"}),
    delete_element=({"delete_element"}, {"DELETE /elements/{item}"}),
    # AI instructions (Settings → AI instructions and each account's page).
    get_instructions=({"get_instructions"}, {"GET /instructions"}),
    update_instructions=({"update_instructions"}, {"PATCH /instructions"}),
    # Publishing and deliveries
    preflight_publish=({"preflight_publish"}, {"POST /drafts/{post_id}/preflight"}),
    publish_draft=({"publish_draft"}, {"POST /drafts/{post_id}/publish"}),
    schedule_draft=({"schedule_draft"}, {"POST /drafts/{post_id}/schedule"}),
    cancel_scheduled=({"cancel_scheduled"}, {"POST /deliveries/{scheduled_post_id}/cancel"}),
    # A single re-time (REST op `reschedule_delivery`) is bulk_deliveries'
    # reschedule for one item: the same check and apply (`mcp/reschedule_ops`).
    bulk_deliveries=({"bulk_deliveries"}, {"POST /deliveries/bulk", "POST /deliveries/{scheduled_post_id}/reschedule"}),
    list_scheduled=({"list_scheduled"}, {"GET /deliveries"}),
    list_published=({"list_published"}, {"GET /deliveries/published"}),
    get_publish_status=({"get_publish_status"}, {"GET /deliveries/{task_id}"}),
    # A sent post's text changed on its network, the app's menu.
    edit_published_post=({"edit_published_post"}, {"POST /posts/{post_id}/edit-on-network"}),
    # The user's own comment under a sent post, now or later.
    comment_on_published_post=({"comment_on_published_post"}, {"POST /posts/{post_id}/comment-on-network"}),
    answer_replies=({"answer_replies"}, {"POST /replies"}),
    # Media
    attach_media_from_url=({"attach_media_from_url"}, {"POST /drafts/{post_id}/media/from-url", "POST /media-library/from-url"}),
    remove_media=({"remove_media"}, {"DELETE /drafts/{post_id}/media/{media_id}"}),
    update_media_alt=({"update_media_alt"}, {"PATCH /drafts/{post_id}/media/{media_id}"}),
    list_media_library=({"list_media_library"}, {"GET /media-library"}),
    attach_media_from_library=({"attach_media_from_library"}, {"POST /drafts/{post_id}/media/from-library"}),
    save_media_to_library=({"save_media_to_library"}, {"POST /media-library"}),
    # The Media page's folders, file moves, order, keep and alt, and Media settings.
    save_media_folder=({"save_media_folder"}, {"POST /media-library/folders", "PATCH /media-library/folders/{folder}"}),
    delete_media_folder=({"delete_media_folder"}, {"DELETE /media-library/folders/{folder}"}),
    update_library_media=({"update_library_media"}, {"PATCH /media-library"}),
    update_media_settings=({"update_media_settings"}, {"PATCH /media-library/settings"}),
    # A file its holder sends itself: an API client, or an AI app with a shell.
    upload_media=({"upload_media"}, {"POST /media-library/upload"}),
    confirm_media_upload=({"confirm_media_upload"}, {"POST /media-library/{asset_id}/confirm"}),
    # What an uploaded video says and shows.
    read_video=({"read_video"}, {"POST /media-library/{asset_id}/read"}),
    # AI images: the quote and the start are one tool's two forms, like imports' two routes.
    generate_image=({"generate_image"}, {"POST /images/quote", "POST /images"}),
    # Fix & format, the chat card's Format: a draft saved, or a text returned.
    format_post=({"format_post"}, {"POST /posts/{post_id}/format", "POST /format"}),
    get_image_generation=({"get_image_generation"}, {"GET /images/{generation_id}"}),
    # AI videos: the same two forms as an image, and its poll.
    generate_video=({"generate_video"}, {"POST /videos/quote", "POST /videos"}),
    get_video_generation=({"get_video_generation"}, {"GET /videos/{generation_id}"}),
    # Joining the user's videos: free, no quote, one call.
    edit_video=({"edit_video"}, {"POST /videos/edit"}),
    # Recreate in 1080p: paid, so a quote and a start, as a video.
    upscale_video=({"upscale_video"}, {"POST /videos/upscale/quote", "POST /videos/upscale"}),
    change_video=({"change_video"}, {"POST /videos/change/quote", "POST /videos/change"}),
    # A hero's voice by the user's connected ElevenLabs or MiniMax: a quote and a start.
    generate_voice=({"generate_voice"}, {"POST /voices/quote", "POST /voices"}),
    # Save frame: free, at once.
    save_video_frame=({"save_video_frame"}, {"POST /videos/frame"}),
    # Trim, cut, join or loop audio: free, at once.
    edit_audio=({"edit_audio"}, {"POST /audio/edit"}),
    # A picture on a background: free, at once.
    put_image_on_background=({"put_image_on_background"}, {"POST /images/background"}),
    # Archive and insights
    get_archive_summary=({"get_archive_summary"}, {"GET /archive/summary"}),
    list_posts=({"list_posts"}, {"GET /archive/posts"}),
    list_replies=({"list_replies"}, {"GET /archive/replies"}),
    list_received_replies=({"list_received_replies"}, {"GET /archive/received-replies"}),
    search_posts=({"search_posts"}, {"GET /archive/search/posts"}),
    search_replies=({"search_replies"}, {"GET /archive/search/replies"}),
    search_replies_by_parent=({"search_replies_by_parent"}, {"GET /archive/search/replies-by-parent"}),
    get_post_media=({"get_post_media"}, {"GET /archive/media/{post_id}"}),
    get_replies_to_answer=({"get_replies_to_answer"}, {"GET /replies-to-answer"}),
    get_performance_summary=({"get_performance_summary"}, {"GET /insights/performance"}),
    get_post_stats=({"get_post_stats"}, {"GET /insights/post-stats"}),
    get_voice_profile=({"get_voice_profile"}, {"GET /insights/voice-profile"}),
    # The app's "Refresh writing profile": a quote, then a start with its token.
    refresh_voice_profile=(
        {"refresh_voice_profile"}, {"POST /insights/voice-profile/quote", "POST /insights/voice-profile/refresh"},
    ),
    # Imports
    preflight_import=({"preflight_import"}, {"POST /imports/quote"}),
    start_import=({"start_import"}, {"POST /imports"}),
    cancel_import=({"cancel_import"}, {"POST /imports/{run_id}/cancel"}),
    list_import_runs=({"list_import_runs"}, {"GET /imports"}),
    get_import_run=({"get_import_run"}, {"GET /imports/{run_id}"}),
    update_import_settings=({"update_import_settings"}, {"PATCH /imports/settings"}),
    # Calendar tasks
    # Webhooks
    list_webhooks=({"list_webhooks"}, {"GET /webhooks"}),
    create_webhook=({"create_webhook"}, {"POST /webhooks"}),
    get_webhook=({"get_webhook"}, {"GET /webhooks/{webhook_id}"}),
    update_webhook=({"update_webhook"}, {"PATCH /webhooks/{webhook_id}"}),
    delete_webhook=({"delete_webhook"}, {"DELETE /webhooks/{webhook_id}"}),
    test_webhook=({"test_webhook"}, {"POST /webhooks/{webhook_id}/test"}),
    rotate_webhook_secret=({"rotate_webhook_secret"}, {"POST /webhooks/{webhook_id}/rotate-secret"}),
    list_webhook_deliveries=({"list_webhook_deliveries"}, {"GET /webhooks/{webhook_id}/deliveries"}),
    # RSS feeds (Settings > Feeds).
    list_feeds=({"list_feeds"}, {"GET /feeds"}),
    preview_feed=({"preview_feed"}, {"POST /feeds/preview"}),
    create_feed=({"create_feed"}, {"POST /feeds"}),
    get_feed=({"get_feed"}, {"GET /feeds/{feed_id}"}),
    update_feed=({"update_feed"}, {"PATCH /feeds/{feed_id}"}),
    check_feed=({"check_feed"}, {"POST /feeds/{feed_id}/check"}),
    delete_feed=({"delete_feed"}, {"DELETE /feeds/{feed_id}"}),
    # Tool connectors (Settings → Connectors): the outside services Postory's chat reads;
    # managed only, their own tools are never callable through MCP or the API.
    list_tool_connectors=({"list_tool_connectors"}, {"GET /tool-connectors"}),
    get_tool_connector_link=({"get_tool_connector_link"}, {"GET /tool-connectors/link/{slug}"}),
    update_tool_connector=({"update_tool_connector"}, {"PATCH /tool-connectors/{connection_id}"}),
    disconnect_tool_connector=({"disconnect_tool_connector"}, {"DELETE /tool-connectors/{connection_id}"}),
    list_tool_connector_activity=({"list_tool_connector_activity"}, {"GET /tool-connectors/activity"}),
)

#: The binary upload step. A REST client holds the file: it gets a presigned
#: link, PUTs the bytes to storage and attaches the stored file. An AI app's file
#: goes to the library first (`upload_media`), then onto a draft by its asset id;
#: chat files and links have `attach_media_from_chat` and `attach_media_from_url`.
_UPLOAD = "A REST client's binary upload onto a draft; over MCP upload_media puts the file in the library and create_draft or attach_media_from_library on the draft."

#: MCP tools with no ``/api/v1`` route, and why.
MCP_ONLY: dict[str, str] = {
    "attach_media_from_chat": (
        "Files pasted into an AI chat, through the host's file params and Postory's upload card; a REST client "
        "uploads its own file with POST /api/v1/media then POST /api/v1/media/{media_id}/attach."
    ),
    "get_draft_media": (
        "Pictures put before the model itself (ImageContent); a REST client, the n8n node too, gets each file's "
        "address from GET /api/v1/drafts/{post_id} and opens it."
    ),
}

#: A permanent delete is only by the user's own hand (
#: "…" — the API may, MCP and
#: the agent may not). Also `POST /drafts/bulk` action `delete`
#: (`bulk_delete_drafts`); the route's archive action is the `bulk_drafts` row.
_PERMANENT_DELETE = (
    "A permanent delete is the user's own act: the API may delete a draft or a never-published "
    "archived post; an AI app over MCP only archives (archive_draft, bulk_drafts) and gives the user the Archive link."
)

#: Library files deleted for good.
_LIBRARY_DELETE = (
    "A permanent delete of library files is the user's own act: the API may; no MCP tool deletes "
    "a library file (save_media_to_library's media_library_full gives the user the Media page link)."
)

#: A sent post deleted from its network, and a dead delivery removed from the
#: calendar.
_NETWORK_DELETE = (
    "Deleting a sent post from its network is permanent and the user's own act: the API may; no "
    "MCP tool deletes one (edit_published_post and list_published give the user the post's Postory link)."
)
_DELIVERY_REMOVE = (
    "Removing a cancelled, failed or skipped delivery is permanent: the API may; MCP stops a "
    "delivery with cancel_scheduled, which keeps its record."
)

#: Disconnecting an account.
_DISCONNECT = (
    "Disconnecting an account deletes its saved data and delivery history and is the user's own "
    "act: the API may; no MCP tool disconnects one (list_accounts gives the user manage_url, Settings → Channels)."
)

#: ``/api/v1`` routes with no MCP tool, and why.
REST_ONLY: dict[str, str] = {
    f"POST {V1}/media": _UPLOAD,
    f"POST {V1}/media/{{media_id}}/attach": _UPLOAD,
    f"DELETE {V1}/drafts/{{post_id}}": _PERMANENT_DELETE,
    f"POST {V1}/posts/{{post_id}}/delete-from-network": _NETWORK_DELETE,
    f"POST {V1}/deliveries/{{scheduled_post_id}}/remove": _DELIVERY_REMOVE,
    f"DELETE {V1}/accounts/{{connection_id}}": _DISCONNECT,
    f"DELETE {V1}/media-library/{{asset_id}}": _LIBRARY_DELETE,
    f"POST {V1}/media-library/delete": _LIBRARY_DELETE,
    f"POST {V1}/media-library/delete/preview": _LIBRARY_DELETE,
    f"GET {V1}/media-library/retention/preview": (
        "What a shorter auto-delete period deletes: only the API sets one; MCP's "
        "update_media_settings refuses it with media_settings_url, where the user sees this preview."
    ),
}

#: What neither transport serves as an operation, and why (no tool, no
#: ``x-postory-operation`` route): kept here so the exception list is whole.
OUTSIDE_BOTH: dict[str, str] = {
    "API keys (create, rotate, scopes, revoke)": (
        "Minting or widening a key from a key or an AI app would be a privilege escalation: keys are managed "
        "only on the web session (/api/api-keys, Postory → MCP → API keys)."
    ),
    "AI-app grants (connect, scopes, pause, revoke)": (
        "The user's consent over AI apps: the web session only (/api/mcp/grants); a connection cannot grant itself."
    ),
    "GET /api/v1/openapi.json": "The API's own description document, not an operation; MCP has tools/list.",
    "CLI device login (/api/v1/cli/login)": "How the CLI obtains a key (the web user approves it); not an operation.",
}


def _chat(**table: set[str]) -> dict[str, frozenset[str]]:
    return {op: frozenset(caps) for op, caps in table.items()}


#: operation (a PARITY row, an MCP_ONLY tool or a REST_ONLY route) -> the chat
#: capabilities that do it (module docstring: what an id names).
CHAT = {
    **_chat(
        # Account and identity: the date, zone, profile and every connected account come in each turn's block.
        get_me={"turn:creator_block"},
        list_accounts={"turn:creator_block", "turn:chat_accounts_line"},
        # The default AI apps and the API use, read by get_my_settings and set by a manage op.
        set_default_account={"manage.set_default_account"},
        # A model named in an action becomes the user's too (agent_v2/saved_models).
        set_default_models={"manage.set_default_model"},
        get_posting_slots={"get_free_slots"},
        # An account's saved weekly times, their switch and finisher: read by part "posting_times", changed by the
        # posting_times action through update_publish_settings' own body, its card's Undo.
        get_publish_settings={"get_my_settings"},
        update_publish_settings={"posting_times"},
        # A post's repeat and Auto-plug, on the post named alone, by set_repeat's and
        # set_auto_plug's own bodies.
        set_repeat={"repeat"},
        set_auto_plug={"auto_plug"},
        get_connect_link={"get_connect_link"},
        get_platform_rules={"get_postory_help", "get_post_setup"},
        # Which networks Postory posts to: the chat's help answers it.
        list_networks={"get_postory_help"},
        # A new choice of an account's setting (a board), by create_account_choice's own body; a later set_settings
        # value "$N" puts a post on it in the same turn.
        create_account_choice={"choice"},
        search_mentions={"search_mentions"},
        # Drafts: a calendar draft is found by find_calendar_posts and read whole once on the board.
        list_drafts={"find_calendar_posts"},
        # A client review's status, expiry and comments: get_draft's review panel.
        get_draft={"find_calendar_posts", "manage.open", "get_post_setup", "share.review_status"},
        create_draft={"create", "manage.save_draft"},
        update_draft={"edit", "thread", "schedule.set_accounts", "schedule.set_settings",
                      "schedule.use_shared_text", "schedule.fix_issues"},
        archive_draft={"manage.archive"},
        restore_draft={"manage.restore"},
        duplicate_draft={"schedule.duplicate"},
        bulk_drafts={"manage.archive"},
        # A post's two no-login links by review_link_ops' own bodies: a review asked again on an
        # unchanged draft answers the same live link.
        create_preview_link={"share.preview"},
        revoke_preview_link={"share.revoke_preview"},
        request_review={"share.review"},
        revoke_review_link={"share.revoke_review"},
        # A message itself; its result is the chat.
        generate_post={"create"},
        get_generation={"create"},
        # Models, post types and image settings by the per-turn list a message may name; the prices are the help's facts.
        list_generation_options={"turn:settings_block", "get_postory_help"},
        # Post labels (part "labels"); the label action runs save_label and delete_label's own bodies.
        list_labels={"get_my_settings"},
        save_label={"label.save"},
        delete_label={"label.delete"},
        # Sets: part "sets"; the set action runs save_set and delete_set's own bodies;
        # a create names one (create.set).
        list_sets={"get_my_settings"},
        save_set={"set.save"},
        delete_set={"set.delete"},
        # Settings → Notifications: part "notifications" reads the four switches, the notifications action runs
        # update_notification_settings' own body.
        update_notification_settings={"notifications"},
        # The Media library's and Channels page's cancel and resume: the renewal action runs set_renewal's own
        # body; part "renewals" reads both.
        set_renewal={"renewal"},
        # The Help menu's report, by send_feedback's own body.
        send_feedback={"support.bug", "support.feature", "support.support", "support.feedback"},
        # Skills
        list_skills={"get_my_settings", "turn:chat_skills_block"},
        save_skill={"manage.save_skill"},
        delete_skill={"manage.delete_skill"},
        # Elements
        list_elements={"get_my_settings"},
        save_element={"manage.save_element"},
        delete_element={"manage.delete_element"},
        # AI instructions: the chat reads them whole (an account's bio, writing-profile text and posting
        # language by part "account") and changes a text, an account's switch, or its bio, profile text or
        # language (set_instructions sections bio, writing_profile, posting_language: the account page's own
        # write, as update_instructions), each a card with its Undo.
        get_instructions={"get_my_settings"},
        update_instructions={"manage.set_instructions", "manage.set_voice"},
        # Publishing and deliveries: issues are get_post_setup's; a publish is the card the user confirms.
        preflight_publish={"get_post_setup"},
        publish_draft={"publish"},
        # retry: a failed post sent again at a time.
        schedule_draft={"schedule.schedule", "schedule.next_slot", "schedule.retry"},
        cancel_scheduled={"schedule.cancel", "published.stop"},
        bulk_deliveries={"schedule.schedule", "schedule.next_slot", "schedule.move", "schedule.cancel"},
        list_scheduled={"get_calendar", "find_calendar_posts"},
        list_published={"find_calendar_posts"},
        # A sent post's part 1 on its network, edit_published_post's own body, no confirmation.
        edit_published_post={"published.edit"},
        comment_on_published_post={"published.comment"},
        get_publish_status={"find_calendar_posts"},
        # The card's Send sends them (reply_send).
        answer_replies={"get_replies_to_answer", "propose_replies"},
        # Media
        remove_media={"edit.remove_media"},
        update_media_alt={"edit.alt_for", "edit.alt_text"},
        list_media_library={"get_post_setup", "get_my_settings"},
        # ``replace_media_id`` is the chat's use_version and the card's Replace.
        attach_media_from_library={"edit.library_file", "media.use_version"},
        attach_media_from_url={"media.attach_url"},
        save_media_to_library={"media.save_to_library"},
        # The Media page: get_my_settings part "media" reads folders, files and settings; each
        # change a card, its Undo where the before-state can come back (library_adapters, media_setting_changes).
        save_media_folder={"library.save_folder"},
        delete_media_folder={"library.delete_folder"},
        update_library_media={"library.update_files"},
        update_media_settings={"library.settings"},
        read_video={"watch_video"},
        # A file straight into the library: in chat the user's pasted photo, no post.
        upload_media={"library.save_photos"},
        confirm_media_upload={"library.save_photos"},
        generate_image={"image", "create.image"},
        # An AI video: the agent starts on ask — the words ask for it, the Video pill priced it before the send,
        # its card follows the clip.
        generate_video={"video"},
        # Joining, trimming or cutting the user's chat videos: the same `video` action with edit_parts.
        edit_video={"video"},
        # Recreating a chat video in 1080p: the same `video` action with upscale and from_video.
        upscale_video={"video"},
        # Changing something inside a chat video: the same `video` action with change and from_video.
        change_video={"video"},
        # The chat calls the user's ElevenLabs or MiniMax itself, its own approval card before it.
        generate_voice={"use_connector"},
        # A still of a chat video into the chat and Media: the same `video` action with frame_at and from_video.
        save_video_frame={"video"},
        # The user's sounds trimmed, cut, joined or looped: its own `audio` action.
        edit_audio={"audio"},
        # A chat photo or a post's picture on a background: its own `backdrop` action.
        put_image_on_background={"backdrop"},
        # The card's Format and the agent's format: a board post (edit mode format) or the user's pasted
        # text made a post (create source format), one formatter.
        format_post={"edit.mode", "create.source"},
        # Files pasted into the chat are its photos.
        attach_media_from_chat={"edit.photos", "create.photos"},
        # Archive and insights
        get_archive_summary={"get_account_data"},
        list_posts={"get_my_posts"},
        # The replies the user wrote: one tool, its modes recent, search and by_parent.
        list_replies={"get_my_replies"},
        list_received_replies={"get_received_replies"},
        search_posts={"get_my_posts", "find_calendar_posts"},
        search_replies={"get_my_replies"},
        search_replies_by_parent={"get_my_replies"},
        # A saved post's image, looked at as a chat photo is (its post_id).
        get_post_media={"look_at_photo"},
        # A draft's photos; a video's words and frames.
        get_draft_media={"look_at_photo", "watch_video"},
        get_replies_to_answer={"get_replies_to_answer"},
        get_performance_summary={"get_my_performance"},
        get_post_stats={"get_post_stats"},
        # Part "voice_profile".
        get_voice_profile={"get_my_settings"},
        # Imports (account-data refreshes): the reads are get_account_data's modes; a refresh is priced first
        # by the data action itself and runs on the user's yes to that price; auto_update
        # answers that there are none.
        preflight_import={"data.refresh"},
        start_import={"data.refresh"},
        cancel_import={"data.cancel_refresh"},
        list_import_runs={"get_account_data"},
        get_import_run={"get_account_data"},
        update_import_settings={"data.auto_update"},
        # The app's "Refresh writing profile": priced first by the data action, run on the user's yes to that
        # price, refresh_voice_profile's own body.
        refresh_voice_profile={"data.rebuild_profile"},
        # RSS feeds (Settings > Feeds): get_my_settings part feeds reads them, one feed's articles, or a link
        # previewed; the feed action runs feed_ops' writes.
        list_feeds={"get_my_settings"},
        get_feed={"get_my_settings"},
        preview_feed={"get_my_settings"},
        create_feed={"feed.create"},
        update_feed={"feed.update"},
        check_feed={"feed.check"},
        delete_feed={"feed.delete"},
    ),
    # A REST client's upload of its own file: in chat the user pastes it.
    f"POST {V1}/media": frozenset({"edit.photos", "create.photos"}),
    f"POST {V1}/media/{{media_id}}/attach": frozenset({"edit.photos"}),
}

_WEBHOOKS = (
    "An API client's integration endpoint and its signing secret, set up by a developer: a secret is never "
    "written into a chat's stored transcript or a model's context, like API keys (OUTSIDE_BOTH)."
)

#: Operations that cannot or must not exist in chat, and why.
NOT_IN_CHAT: dict[str, str] = {
    f"DELETE {V1}/drafts/{{post_id}}": (
        "A permanent delete is the user's own act: the agent never deletes permanently; an ask for "
        "it gets the Archive link (CHAT_ONLY manage.delete_forever)."
    ),
    f"POST {V1}/posts/{{post_id}}/delete-from-network": (
        "Deleting a sent post from its network is the user's own act: the agent never deletes "
        "one; an ask for it gets the post's link, whose menu in Postory deletes it (CHAT_ONLY published.delete)."
    ),
    f"POST {V1}/deliveries/{{scheduled_post_id}}/remove": (
        "Removing a dead delivery is permanent: the agent never removes one; it cancels "
        "(schedule.cancel) and the user removes it in the calendar."
    ),
    f"DELETE {V1}/accounts/{{connection_id}}": (
        "Disconnecting an account takes its data with it: the agent never disconnects one; an "
        "ask for it gets the Channels page link (CHAT_ONLY manage.disconnect)."
    ),
    "get_video_generation": (
        "A transport's poll of a running generation: the chat's video card follows its own clip, which lands in "
        "the chat and the library; there is no generation id to read."
    ),
    "list_examples": (
        "The chat's own examples are the gallery under it and the site's \"Use this example\", which opens one as a "
        "new chat with its words, photos and settings in the composer; the chat's model has no use for the list."
    ),
    "get_image_generation": (
        "A transport's poll of a running generation: the chat draws its picture within the turn (image) and the "
        "result lands on the post or in the chat; there is no generation id to read."
    ),
    **{op: (
        "A permanent delete of library files is the user's own act: the agent never deletes one, "
        "nor previews it, nor shortens an auto-delete period; the user does it in Postory's Media page."
    ) for op in (
        f"DELETE {V1}/media-library/{{asset_id}}", f"POST {V1}/media-library/delete",
        f"POST {V1}/media-library/delete/preview", f"GET {V1}/media-library/retention/preview",
    )},
    # Tool connectors: a turn may carry a connector's data, which must never steer the model into
    # loosening a tool's approval or removing a connection; the chat gives the Settings → Connectors link.
    "update_tool_connector": (
        "A tool connector's switch and its tools' policies decide what the chat's model may call without asking: "
        "the model that a connector's data reaches never changes them; the user does in Settings → Connectors."
    ),
    "disconnect_tool_connector": (
        "Disconnecting revokes the service's sign-in and deletes the connection: the user's own act in Settings → "
        "Connectors, never the chat's model, which a connector's data may reach."
    ),
    **{op: _WEBHOOKS for op in (
        "list_webhooks", "create_webhook", "get_webhook", "update_webhook", "delete_webhook", "test_webhook",
        "rotate_webhook_secret", "list_webhook_deliveries",
    )},
}

#: Operations the chat should do and cannot yet: the Postory Agent's backlog, each gap plainly.
CHAT_GAP: dict[str, str] = {
    # Tool connectors (plan stage B): get_my_settings reads the user's connectors and the chat
    # offers the Settings → Connectors link; until B lands neither is served.
    "list_tool_connectors": "Stage B (AGENT): get_my_settings reads the user's tool connectors.",
    "get_tool_connector_link": "Stage B (AGENT): the chat offers the Settings → Connectors link to connect one.",
    "list_tool_connector_activity": (
        "The connectors' call log in chat: not in the plan's stage B; the user reads it in Settings → Connectors."
    ),
    # Sets: the chat's half is stage S3 of, built in the same build before its merge.
}

#: Chat writes (``apply_actions`` kinds and ops) no operation carries, and why.
CHAT_ONLY: dict[str, str] = {
    "share.chat": "The public link of a Postory chat: MCP and the API have no Postory chat to share.",
    "share.chat_status": "Says whether this Postory chat is public (share.chat).",
    "share.revoke_chat": "Makes this Postory chat private again (share.chat).",
    "accounts": (
        "The chat's own account set (\"Write for\") its board's drafts follow; MCP and the API name the accounts "
        "on each draft (create_draft, update_draft connection_ids)."
    ),
    "manage.undo": (
        "Takes back the chat's last change to its posts; MCP and the API have no turn to undo (update_draft "
        "writes). A settings change (instructions, style, skills, an account's bio, profile, language and "
        "posting times) is undone by its card's Undo; a repeat or an Auto-plug by the same action (stop, "
        "min_likes 0): copies a series made and a plug that fired stay, so there is no before-state to restore. "
        "A choice made on the network (a new board) stays there: Undo puts a post's earlier setting back, and the "
        "choice's reply says the user deletes it on the network."
    ),
    "manage.delete_forever": (
        "Answers an ask to delete forever with the Archive link and deletes nothing."
    ),
    **{op: (
        "The chat's own public read-only link (made, read or revoked): neither MCP nor the API has a "
        "chat to list, read or name. A post's link has its operations."
    ) for op in ("share.chat", "share.chat_status", "share.revoke_chat")},
    "published.delete": (
        "Answers an ask to delete a sent post from its network with the post's link in Postory and on each "
        "network, and deletes nothing."
    ),
    "library.save_file": (
        "Saves a file a connector returned in this chat to Media, by the ref use_connector gave: only the Postory "
        "Agent runs connector calls, so an MCP or API client holds its own file and adds it by the media-library "
        "upload or attach_media_from_url."
    ),
    "library.delete_files": (
        "Answers an ask to delete library files, preview a delete or shorten an auto-delete period with the Media "
        "settings link and changes nothing."
    ),
    "manage.disconnect": (
        "Answers an ask to disconnect an account with the Channels page link and disconnects nothing ("
        "DELETE /accounts/{connection_id} is NOT_IN_CHAT)."
    ),
}

_D118 = (
    "One feature, every surface (chat, MCP and API v1 do what the app does by hand): add the "
    "Postory Agent's capability that does it to CHAT (a tool in agent_v2.workflow.CHAT_AGENT_TOOLS, an "
    "apply_actions kind or op in agent_v2/actions.py, built in the same change), or a CHAT_GAP entry naming the "
    "gap for AGENT to build, or a NOT_IN_CHAT entry with the reason it cannot exist in chat."
)


def _served_tools() -> set[str]:
    import app.main  # noqa: F401 — fills TOOL_MANIFEST

    return set(TOOL_MANIFEST)


def _served_routes(app) -> dict[str, str]:
    return {
        f"{method} {route.path_format}": route.openapi_extra[OPERATION_KEY]
        for route in public_routes(app)
        for method in sorted(route.methods)
    }


def _once(names: list[str], what: str) -> None:
    twice = sorted({n for n in names if names.count(n) > 1})
    assert not twice, f"{what} listed more than once: {twice}"


def test_every_mcp_tool_has_its_route():
    listed = [t for tools, _ in PARITY.values() for t in tools] + list(MCP_ONLY)
    _once(listed, "MCP tools")
    missing = sorted(_served_tools() - set(listed))
    assert not missing, (
        f"MCP tools with no /api/v1 route: {missing}. Add the route (same operation, through "
        "v1_invoke.invoke) and its row in PARITY, or an MCP_ONLY entry with the reason it cannot exist on REST."
    )


def test_every_route_has_its_mcp_tool(fastapi_app):
    listed = [r for _, routes in PARITY.values() for r in routes] + list(REST_ONLY)
    _once(listed, "routes")
    missing = sorted(set(_served_routes(fastapi_app)) - set(listed))
    assert not missing, (
        f"/api/v1 routes with no MCP tool: {missing}. Make the operation an @mcp_tool and add its "
        "row in PARITY, or a REST_ONLY entry with the reason it cannot exist on MCP."
    )


def test_no_exception_is_served_as_an_operation(fastapi_app):
    """``OUTSIDE_BOTH`` stays outside: no tool and no public route manages keys or grants."""
    names = " ".join(_served_tools()) + " " + " ".join(_served_routes(fastapi_app))
    for word in ("api_key", "api-key", "grant", "openapi", "cli/login"):
        assert word not in names, word


def _chat_capabilities() -> tuple[set[str], set[str]]:
    """(every capability the Home chat's agent serves, its writes): the facts it is built from."""
    from app.agents.graph.agent_v2 import actions, prompt
    from app.agents.graph.agent_v2.apply_tool import TOOL_NAME
    from app.agents.graph.agent_v2.workflow import CHAT_AGENT_TOOLS

    tools = {getattr(tool, "name", None) or tool.__name__ for tool in CHAT_AGENT_TOOLS}
    turn = {f"turn:{name}" for name in prompt.chat_agent_instruction.__code__.co_names
            if callable(vars(prompt).get(name))}
    writes, fields = set(), set()
    if TOOL_NAME in tools:
        for model in get_args(get_args(actions.Action)[0]):
            (kind,) = get_args(model.model_fields["kind"].annotation)
            op = model.model_fields.get("op")
            writes |= {f"{kind}.{name}" for name in get_args(op.annotation)} if op else {kind}
            fields |= {kind} | {f"{kind}.{name}" for name in model.model_fields if name not in ("kind", "op")}
    return tools | turn | writes | fields, writes


def test_every_operation_has_its_chat_side(fastapi_app):
    keys = [*CHAT, *NOT_IN_CHAT, *CHAT_GAP]
    _once(keys, "chat entries (CHAT, NOT_IN_CHAT, CHAT_GAP)")
    owner = {name: op for op, (tools, routes) in PARITY.items() for name in (*tools, *routes)}
    owner |= {name: name for name in (*MCP_ONLY, *REST_ONLY)}
    served = [(f"MCP tool {t}", t) for t in sorted(_served_tools())]
    served += [(f"route {r}", r) for r in sorted(_served_routes(fastapi_app))]
    missing = sorted(f"{what} (operation {owner[name]})" for what, name in served
                     if name in owner and owner[name] not in keys)
    assert not missing, f"No chat side for: {missing}. {_D118}"
    unknown = sorted(set(keys) - set(owner.values()))
    assert not unknown, f"chat entries for no PARITY, MCP_ONLY or REST_ONLY operation: {unknown}"


def test_every_chat_write_maps_to_an_operation():
    _, writes = _chat_capabilities()
    mapped = set().union(*CHAT.values())
    both = sorted(set(CHAT_ONLY) & mapped)
    assert not both, f"in CHAT and CHAT_ONLY at once: {both}"
    loose = sorted(writes - mapped - set(CHAT_ONLY))
    assert not loose, (
        f"chat writes with no MCP/API operation: {loose}. Add the MCP tool and /api/v1 route "
        "(INTEGRATIONS) and map them in CHAT, or a CHAT_ONLY entry with the reason it exists only in chat."
    )


def test_the_agent_never_deletes_permanently():
    """The permanent delete stays out of chat, its ask answered with the Archive link (a post)
    or the Media settings link (a library file, a shorter auto-delete period)."""
    assert f"DELETE {V1}/drafts/{{post_id}}" in NOT_IN_CHAT
    for op in (f"POST {V1}/posts/{{post_id}}/delete-from-network", f"POST {V1}/deliveries/{{scheduled_post_id}}/remove"):
        assert op in NOT_IN_CHAT and op in REST_ONLY  # Never MCP, never the agent
    assert "manage.delete_forever" in CHAT_ONLY and "published.delete" in CHAT_ONLY
    for op in (f"DELETE {V1}/media-library/{{asset_id}}", f"POST {V1}/media-library/delete",
               f"POST {V1}/media-library/delete/preview", f"GET {V1}/media-library/retention/preview"):
        assert op in NOT_IN_CHAT
    assert "library.delete_files" in CHAT_ONLY
    # Nor disconnects an account: the ask gets the Channels page link.
    assert f"DELETE {V1}/accounts/{{connection_id}}" in NOT_IN_CHAT and "manage.disconnect" in CHAT_ONLY

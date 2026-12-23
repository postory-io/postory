"""The REST wording of an operation's instructions (B5 qa).

An operation's answer is written for an AI app on MCP: a hint names the next
TOOL ("Poll get_publish_status with that task_id", "cancel_scheduled returns
it to a draft", "say yes in this chat"). On ``/api/v1`` the same answer must
name the next ROUTE instead. The source marks such a sentence with a fixed id
— ``hint_id`` for its ``hint`` / ``note``, ``message_id`` for its ``message``
— and :func:`rest_text` swaps in the REST sentence for that id here, in every
dict of an answer or a refusal (``v1_invoke.json_answer`` /
``problem_response``). Nothing reads the words: the id decides,
and MCP's wording is untouched.

``{post_id}``, ``{task_id}``, ``{scheduled_post_id}``, ``{media_id}``, ``{run_id}`` and ``{generation_id}`` in a
REST sentence are filled from the same dict's own field of that name (our own
ids); without one the placeholder stays, as the route template it is. So are
the counts ``{published_part_count}`` / ``{part_count}`` / ``{limit}``,
``{rate_class}`` / ``{window}`` (our enum values, lower-cased),
``{platform}`` (the platform's name, from the dict's slug) and ``{network}``
(that slug as is, a route segment).
"""

from __future__ import annotations

from typing import Any

from app.api.v1_rest_text_ops import _GENERATION, _REPLIES, _RUN, _START_IMPORT, _VOICE, OPERATION_TEXT
from app.mcp.reply_publish_ops import MAX_ITEMS as _REPLY_BATCH
from app.edition_text import sold

_DELIVERIES = "GET /api/v1/deliveries"
_STATUS = "GET /api/v1/deliveries/{task_id}"
_CANCEL = "POST /api/v1/deliveries/{scheduled_post_id}/cancel"
_RESCHEDULE = "POST /api/v1/deliveries/{scheduled_post_id}/reschedule"
_DRAFT = "GET /api/v1/drafts/{post_id}"
_IS_POST = "That id is a draft's post_id, not a {want}. "
_IS_SCHEDULED = "That id is a scheduled_post_id (one queued delivery), not a draft's post_id. "
_IS_TASK = "That id is a publish task_id (a publish-now delivery), not a {want}. "
_X_ID = "That is an X post id, not a Postory id. "
_PREFLIGHT = "POST /api/v1/drafts/{post_id}/preflight"
_PUBLISH = "POST /api/v1/drafts/{post_id}/publish"
_SET_DEFAULT = "PUT /api/v1/accounts/{connection_id}/default"
_PICK = "Pass connection_id (a draft: connection_ids, every pick in one draft) for the account(s) to act for, from accounts"
#: id -> the fields it replaces, in REST words. Keys: ``hint``, ``note``,
#: ``write_choice`` (by ``hint_id``) and ``message`` (by ``message_id``).
REST_TEXT: dict[str, dict[str, str]] = {
    # An unknown set.
    "list_sets": {"hint": "GET /api/v1/sets lists them; POST /api/v1/sets saves a draft as one."},
    # MCP names its tool; a route names none.
    "unsupported_platform": {
        "message": "This route works with {works_with} accounts; this connection is a {platform} account.",
    },
    # A Create character sheet's answer: the element route, not the tool.
    "save_character": {
        "note": "A character sheet: unless it is saved already, offer to save it as a Character element (POST "
        "/api/v1/elements, category character, this image's asset_id, a name for the hero) so later images and videos "
        "call it by @slug. On the way to a video the steps left are, in order: the place (an image with skill "
        "create-location), the hero's voice (POST /api/v1/voices/quote), the script, then a cheap draft.",
    },
    # A Create location sheet's answer.
    "save_location": {
        "note": "A location sheet: unless it is saved already, offer to save it as a Location element (POST "
        "/api/v1/elements, category location, this image's asset_id, a name for the place) so later images and videos "
        "call it by @slug. On the way to a video the steps left are, in order: the hero's voice when the hero speaks "
        "and has none (POST /api/v1/voices/quote), the script, then a cheap draft.",
    },
    # A hero's voice (`generate_voice`).
    "voice_sample_connect": {
        "note": "Postory makes voices with the user's own ElevenLabs or MiniMax account, and none is ready. Give them "
        "the connect_url of the one they choose, then ask again with the same words. An MP3 or WAV of 2-15 s of a "
        "voice they may use works too (POST /api/v1/elements, category voice).",
    },
    "voice_sample_quote": {
        "note": "Show the user the voice and the sample's words; it spends their own credits at that service, none of "
        "Postory's. POST /api/v1/voices with the confirmation_token after their yes.",
    },
    "voice_sample_made": {
        "note": "The user listens and picks one. Then POST /api/v1/elements: category voice, that asset_id, a name, "
        "text = the voice in a few words, characters = the hero it belongs to. A sample with fits false is too long "
        "or too short for a voice element.",
    },
    "voice_sample_token_expired": {
        "message": "This confirmation is expired or already used. Ask POST /api/v1/voices/quote again.",
    },
    "voice_sample_token_mismatch": {
        "message": "That confirmation was issued for a different voice. Ask POST /api/v1/voices/quote for this one.",
    },
    "voice_service_unready": {
        "message": "The connected service cannot make the voice now. Nothing was made. POST /api/v1/voices/quote "
        "answers what the connection needs.",
    },
    "default_skill_no_delete": {
        "message": "That is one of Postory's default skills: it can't be deleted. Turn it off instead "
        "(PATCH /api/v1/skills/{skill} with enabled false).",
    },
    # A `network_settings` field the creator picks on Postory's review screen.
    "creator_preview": {
        "message": "The network_settings fields named in `fields` are picked by the creator on Postory's "
        "{platform} review screen for each delivery, never set on a draft. Leave them out: "
        "POST /api/v1/drafts/{post_id}/schedule or /publish answers that screen's link (preview_url) for the "
        "user to open.",
    },
    # `get_platform_rules` `creator_choices`: the settings picked on Postory's review screen.
    "creator_choices": {
        "note": "Not in settings_schema and not settable through network_settings: the settings named in "
        "`fields`. The account's owner picks them on Postory's review screen for each delivery; the draft's "
        "page does not show them. That screen's link (preview_url) comes in the answer of "
        "POST /api/v1/drafts/{post_id}/schedule, /publish or /preflight.",
    },
    # A new account choice made (or found): how a draft takes it.
    "set_account_choice": {
        "hint": "Set it on a draft: PATCH /api/v1/drafts/{post_id} network_settings {connection_id: {field: value}}.",
    },
    # A setting the user must pick, still empty at schedule, publish or preflight.
    "pick_account_choice": {
        "hint": "GET /api/v1/platforms/{network}/rules?connection_id=… lists the account's own choices of "
        "`setting` (account_choices; POST /api/v1/accounts/{connection_id}/choices/{setting} makes one only when "
        "the user asks); set one with PATCH /api/v1/drafts/{post_id} network_settings "
        "{connection_id: {setting: value}}.",
    },
    "fill_setting": {
        "hint": "Set `setting` with PATCH /api/v1/drafts/{post_id} network_settings "
        "{connection_id: {setting: value}} (GET /api/v1/platforms/{network}/rules settings_schema).",
    },
    # A cover setting that is no live library image of the user's.
    "cover_from_library": {
        "hint": "GET /api/v1/media-library?type=image lists the library's image ids; POST /api/v1/media-library "
        "saves a draft's image there.",
    },
    "cancel_to_edit": {"hint": f"{_CANCEL} returns it to a draft ({_DRAFT} lists its schedules), then edit it."},
    "cancel_to_remove": {"hint": f"{_CANCEL} returns it to a draft ({_DRAFT} lists its schedules), then try again."},
    # An archive's answer: on MCP only the user deletes for
    # good; the API may, through its delete routes.
    "delete_in_archive": {
        "note": "POST /api/v1/drafts/{id}/restore or the Postory Archive (archive_url) restores it. "
        "DELETE /api/v1/drafts/{id} deletes it permanently if it was never published.",
    },
    # An archive of a post that went out: no restore, a copy. Not the
    # Archive: it is listed under Published and the Archive's delete refuses it.
    "sent_in_archive": {
        "note": "It went out, so it is not restored; POST /api/v1/drafts/{id}/duplicate copies it into a new draft.",
    },
    # An archived post: restored if it never went out, else copied.
    "restore_archived": {"hint": "POST /api/v1/drafts/{post_id}/restore makes it a draft again."},
    "restore_or_copy": {
        "hint": "POST /api/v1/drafts/{post_id}/restore makes one that never went out a draft again; "
        "POST /api/v1/drafts/{post_id}/duplicate copies any post.",
    },
    # An archived post's edit: one that went out takes an edit on its network.
    "restore_copy_or_edit": {
        "hint": "POST /api/v1/drafts/{post_id}/restore makes one that never went out a draft again; "
        "POST /api/v1/drafts/{post_id}/duplicate copies any post; POST /api/v1/posts/{post_id}/edit-on-network "
        "changes the text of one that went out, on its network.",
    },
    # list_published's first page: the API deletes from a network, MCP never does.
    "delete_from_network": {
        "note": "POST /api/v1/posts/{post_id}/delete-from-network deletes a post from its network, permanently "
        "(an item's post_id and id as delivery_ids).",
    },
    "duplicate_to_repost": {"hint": "POST /api/v1/drafts/{post_id}/duplicate makes a new draft from it."},
    # A client review asked for a post that is no draft, or a draft with no account.
    "restore_then_review": {
        "hint": "POST /api/v1/drafts/{post_id}/restore makes it a draft again; then request the review.",
    },
    "duplicate_then_review": {
        "hint": "POST /api/v1/drafts/{post_id}/duplicate copies it into a new draft; request the review on the copy.",
    },
    "accounts_then_review": {
        "hint": "PATCH /api/v1/drafts/{post_id} with connection_ids gives the draft its accounts; then request "
        "the review.",
    },
    # A repeat starts from a delivery.
    "schedule_then_repeat": {"hint": "POST /api/v1/drafts/{post_id}/schedule queues it; then set the repeat."},
    "poll_task_then_repeat": {
        "hint": f"Poll {_STATUS}; once it has ended, PUT /api/v1/drafts/{{post_id}}/repeat again for what to do next.",
    },
    "account_choice_then_repeat": {
        "hint": f"Pick one of accounts; {_SET_DEFAULT} makes it the default, or POST /api/v1/drafts/{{post_id}}/schedule "
        "with its connection_id queues the post there; then PUT /api/v1/drafts/{post_id}/repeat again.",
    },
    "account_gone_then_repeat": {
        "hint": "Pick one of accounts; POST /api/v1/drafts/{post_id}/schedule with its connection_id queues the "
        "post there; then PUT /api/v1/drafts/{post_id}/repeat again.",
    },
    "account_gate_then_repeat": {
        "message": "This post is not scheduled yet, and POST /api/v1/drafts/{post_id}/schedule would refuse it for "
        "this account (issues): a repeat starts from a scheduled delivery. Once the account is fixed, "
        "PUT /api/v1/drafts/{post_id}/repeat again.",
    },
    "duplicate_then_repeat": {
        "hint": "POST /api/v1/drafts/{post_id}/duplicate copies it (draft.id); POST /api/v1/drafts/<draft.id>/schedule "
        "queues the copy; then PUT /api/v1/drafts/<draft.id>/repeat.",
    },
    "bulk_delete_in_archive": {
        "note": "The posts marked ok were archived. Those that never went out are in the Postory Archive "
        "(archive_url): POST /api/v1/drafts/{post_id}/restore restores one, and POST /api/v1/drafts/bulk with "
        "action delete deletes them permanently. Those that went out are not restored; "
        "POST /api/v1/drafts/{post_id}/duplicate copies one into a new draft.",
    },
    "cancel_delivery_first": {
        "hint": f"Cancel the delivery first with {_CANCEL} ({_DELIVERIES} lists them), then try again.",
    },
    "scheduled_sending": {"hint": f"{_DELIVERIES} shows how it ended."},
    "poll_task": {"hint": f"Poll {_STATUS}."},
    "reschedule_existing": {
        "hint": f"{_RESCHEDULE} moves it to another time.",
        "note": f"This post already has a delivery queued for that account. Re-time it with {_RESCHEDULE}.",
    },
    "delivery_not_found": {
        "message": "That scheduled delivery was not found. It may already be cancelled (cancelling removes it "
        f"from the queue) or published — check {_DELIVERIES} or {_STATUS}.",
    },
    "delivery_changed": {
        "message": "This delivery changed while it was being moved: it is no longer queued for the time it "
        f"had. Check {_DELIVERIES} and try again.",
    },
    "credits_held_list": {
        "note": "Held for publish credits: the listed deliveries. Once the account has credits again (buy_url), call "
        "POST /api/v1/drafts/{post_id}/schedule with each one's post_id and its connection_id and a new "
        "scheduled_at to queue it again; add allow_republish=true where republish is true (already published "
        "there).",
    },
    "credits_held_one": {
        "note": "Held for publish credits. Once the account has credits again (buy_url), call "
        "POST /api/v1/drafts/{post_id}/schedule with its post_id and its connection_id and a new scheduled_at to "
        "queue it again; add allow_republish=true where republish is true (already published there).",
    },
    "publish_now_not_listed": {
        "note": "Publish-now posts are not in this scheduled list. GET /api/v1/deliveries/published reads both "
        "direct and scheduled deliveries by actual send time, even when a direct post was later deleted on "
        "the platform.",
    },
    "published_no_link": {
        "note": f"Published: the post is live. The permalink is not recorded yet; {_STATUS} returns it.",
    },
    "publish_pending": {
        "note": "NOT confirmed yet: the delivery is still in progress. Do not tell the user it was posted. "
        f"Poll {_STATUS} before reporting any outcome, and do not publish again.",
    },
    "publish_superseded": {
        "note": "This attempt failed, but the post went out on {platform} on this account later: tell the user "
        "it is published there, never that it failed or was not posted. Do not publish it again. "
        "GET /api/v1/deliveries/published has its permalink.",
    },
    # `publish_outcome.outcome_body`'s failed note when the account must be
    # reconnected (FAILED + RECONNECT [+ PARTIAL]), in REST words.
    "publish_failed_reconnect": {
        "note": "NOT published: the delivery failed. Tell the user it failed and why (last_error). Never say "
        "it was posted or is on its way. The {platform} account must be reconnected "
        f"first: show the user reconnect_url and hint, then call {_PREFLIGHT} again once they have.",
    },
    "publish_failed_reconnect_partial": {
        "note": "NOT published: the delivery failed. Tell the user it failed and why (last_error). Never say "
        "it was posted or is on its way. The {platform} account must be reconnected "
        f"first: show the user reconnect_url and hint, then call {_PREFLIGHT} again once they have. "
        "{published_part_count} of {part_count} parts went out, so the thread is incomplete: send the user to "
        "recovery_url to resume it. Do not publish again.",
    },
    "publish_api_key": {
        "note": "No approval step for an API key: publish with POST /api/v1/drafts/{post_id}/publish and this "
        "confirmation_token.",
    },
    "reply_api_key": {
        "note": "No approval step for an API key: send the batch with POST /api/v1/replies and this "
        "confirmation_token. Replies are queued at least a minute apart.",
    },
    "publish_chat_approval": {
        "note": "No approval_url: show the user this preview (account, full text, media) and "
        "cost.credits_per_delivery; publish with POST /api/v1/drafts/{post_id}/publish and this "
        "confirmation_token only after they explicitly say yes.",
    },
    "reply_chat_approval": {
        "note": "The user has NOT yet agreed to this priced batch; any earlier yes was before they saw it. "
        "Show them every reply below — who it answers and its exact text — and cost.credits_total; say "
        "replies use the account queue and are queued at least a minute apart (no exact finish time). Call "
        "POST /api/v1/replies with this confirmation_token only after they explicitly say yes after seeing that.",
    },
    "reply_already_sent": {
        "message": "This reply has already been answered from this app or key — that answer is on its way "
        f"or already out. {_DELIVERIES} or GET /api/v1/archive/replies shows it.",
    },
    "file_not_url": {
        "hint": "For a file on your computer: POST /api/v1/media (a presigned upload), PUT the file, then "
        "POST /api/v1/media/{media_id}/attach. This route needs a public https:// link to the file itself.",
    },
    "stats_post_id": {
        "hint": "post_id is a Postory post id from GET /api/v1/deliveries/published, GET /api/v1/drafts or "
        f"{_DELIVERIES}; for a post made on the platform pass platform_post_id.",
    },
    "stats_post_undelivered": {
        "hint": f"Read that delivery with {_STATUS}: it says whether it is still running, queued or failed and "
        "why. Stats exist only once it is published; do not publish it again while it is still running.",
    },
    "x_post_id.post_id": {"hint": f"{_X_ID}post_id comes from GET /api/v1/drafts or POST /api/v1/drafts."},
    "x_post_id.task_id": {
        "hint": f"{_X_ID}A delivery id comes from POST /api/v1/drafts/{{post_id}}/publish (task_id) or "
        f"{_DELIVERIES} (scheduled_post_id).",
    },
    "x_post_id.scheduled_post_id": {
        "hint": f"{_X_ID}scheduled_post_id comes from {_DELIVERIES} or {_DRAFT} (its schedules).",
    },
    "account_choice": {"hint": f"{_PICK}, or set a default with {_SET_DEFAULT}."},
    "account_choice.has_default": {"hint": f"{_PICK}."},
    "write_choice": {
        "write_choice": "No account named and no default: a write needs connection_id (a draft: connection_ids), "
        f"or set a default with {_SET_DEFAULT}.",
    },
    "account_ids": {"hint": "GET /api/v1/accounts returns the connection_id of every connected account."},
    "refresh_running": {
        "hint": f"A refresh is under way{sold(' and holds 1 credit, charged when its data lands')}; this answer is the "
        f"archive before it lands, and {_RUN} with refreshing.run_id shows what landed.",
    },
    "archive_post_not_found": {
        "message": "Postory's archive of this account holds no post with that id or link. A post is saved when "
        "the account is refreshed (GET /api/v1/archive/posts refreshes it).",
    },
    "archive_reply_not_found": {
        "message": "Postory's archive of this account holds no received reply with that link. Received replies "
        "are saved when the replies under the user's posts are read (GET /api/v1/archive/received-replies).",
    },
    "stats_counts_pending": {
        "note": "Postory has not saved this post's counts yet; they arrive with the account's next posts "
        "refresh (GET /api/v1/archive/posts refreshes them).",
    },
    "empty_part": {
        "hint": "Give the part text, or leave it out of `parts` to delete it (that deletes its attachments too). "
        "`media_ids: []` only detaches media from the part — it never deletes a file; "
        "DELETE /api/v1/drafts/{post_id}/media/{media_id} does.",
    },
    "add_parts_first": {"hint": "PATCH /api/v1/drafts/{post_id} adds parts; attach media after they exist."},
    # The media refusals carry post_id and (one account) platform (``posts/media_url_rules``);
    # the part's own media_ids are the draft's to list, so no {media_id} here.
    "media_multi_account": {
        "hint": "The file is stored once for every account of the draft. Drop the account that cannot take it "
        "(PATCH /api/v1/drafts/{post_id} with connection_ids), spread the files over several parts, or make a "
        "separate draft for that account.",
    },
    "media_free_part": {
        "hint": "Deleting one of the part's files frees it (GET /api/v1/drafts/{post_id} lists their media_ids; "
        "DELETE /api/v1/drafts/{post_id}/media/ with that id), or attach to another part.",
    },
    "media_free_only_part": {
        "hint": "Deleting one of the post's files frees it (GET /api/v1/drafts/{post_id} lists their media_ids; "
        "DELETE /api/v1/drafts/{post_id}/media/ with that id): this network takes one part.",
    },
    "media_file_unfit": {
        "hint": "This file was not attached, and the same file is refused again. Make a new "
        "file within the limit named above (GET /api/v1/platforms/{network}/rules lists the network's limits) and "
        "upload that: POST /api/v1/media, or POST /api/v1/drafts/{post_id}/media/from-url.",
    },
    "media_multi_account_file": {
        "hint": "This file was not attached, and the same file is refused again. Make a new file within the "
        "limits named above (GET /api/v1/platforms/ with an accounts_refusing platform, then /rules, lists them) "
        "and upload that, drop the account that cannot take it (PATCH /api/v1/drafts/{post_id} with "
        "connection_ids), or make a separate draft for that account.",
    },
    "publish_each_account": {
        "note": f"Each ok delivery has its own confirmation_token. Call {_PUBLISH} once per account, with that "
        "account's connection_id and token.",
    },
    "republish_warning.archived": {
        "message": "This post is archived (it may never have been published) and must be restored from the "
        f"Archive in Postory (Calendar → List) before publishing. {_PUBLISH} refuses it unless allow_republish=true is passed.",
    },
    "schedule_republish": {
        "hint": "Pass allow_republish=true to POST /api/v1/drafts/{post_id}/schedule, with this connection_id, "
        "to post it there again, or create a new draft.",
    },
    "republish_warning.published": {
        "message": f"This post has already been published to that account. {_PUBLISH} refuses it unless "
        "allow_republish=true is passed.",
    },
    "republish_warning.unconfirmed": {
        "message": "An earlier delivery of this post to that account was never confirmed by the platform: it may "
        f"already be live. {_PUBLISH} refuses it unless allow_republish=true is passed.",
    },
    "publish_token_mismatch": {
        "message": f"That confirmation was issued for a different publish. Call {_PREFLIGHT} for this one.",
    },
    "publish_token_expired": {
        "message": f"This confirmation is expired or already used. Call {_PREFLIGHT} again.",
    },
    "publish_browser_required": {
        "message": "This account now requires approval in Postory for every publish, so a confirmation without "
        f"it no longer counts. Call {_PREFLIGHT} again and give the user its approval_url.",
    },
    "publish_draft_changed": {
        "message": f"The draft changed after the preview, so it was not published. Call {_PREFLIGHT} again and "
        "show the new preview.",
    },
    "reply_draft_changed": {
        "message": "This reply's text changed after this preview (a newer preview rewrites the same draft), so "
        f"it was not sent and not charged. Call {_REPLIES} again with the replies still to send "
        "and confirm with its confirmation_token. Draft publish routes do not "
        "send replies.",
    },
    "reply_browser_required": {
        "message": "This account now requires approval in Postory for every reply, so a confirmation without it "
        f"no longer counts. Call {_REPLIES} again without a confirmation_token and give the user its approval_url.",
    },
    "reply_solo": {"message": f"A reply is sent with {_REPLIES}, not scheduled in a batch."},
    "reply_batch_max": {
        "message": f"A batch answers at most {_REPLY_BATCH} replies. Send the rest in a second {_REPLIES} "
        "call, after this one is approved.",
    },
    "not_a_web_url": {
        "message": "That is not a web link. This route fetches a public https:// link to the file itself; a "
        "path on a computer cannot be read from a URL.",
    },
    "wrong_id.post_id.scheduled": {
        "hint": _IS_SCHEDULED + "Read it with GET /api/v1/deliveries/{id}; its post_id is the draft.",
    },
    "wrong_id.post_id.task": {
        "hint": _IS_TASK.replace("{want}", "draft's post_id")
        + "Read it with GET /api/v1/deliveries/{id}; its post_id is the draft.",
    },
    "wrong_id.task_id.post": {
        "hint": _IS_POST.replace("{want}", "delivery id")
        + f"{_DRAFT} lists its schedules; each schedule id works here, as does a publish answer's task_id.",
    },
    "wrong_id.scheduled_post_id.task": {
        "hint": _IS_TASK.replace("{want}", "scheduled_post_id") + f"It cannot be cancelled; {_STATUS} reads it.",
    },
    **OPERATION_TEXT,
    "wrong_id.scheduled_post_id.post": {
        "hint": _IS_POST.replace("{want}", "scheduled_post_id")
        + f"Take the scheduled_post_id from {_DRAFT} (its schedules) or {_DELIVERIES}.",
    },
    # `mcp.ratelimit._limited`: MCP's words are for an AI app; the bucket is
    # per Postory user, MCP and REST together.
    "rate_limited": {
        "message": "You have reached Postory's limit of {limit} {rate_class} calls per {window}: one budget per "
        "Postory user, shared by all of the user's API keys and AI apps. Retry after the number of seconds in "
        "the Retry-After header.",
    },
    # `reply_prep_ops.post_block`: what a refresh reaches.
    "reply_fetch_hint": {
        "fetch_hint": f"A refresh ({_START_IMPORT}{sold(', 1 credit')}) fetches the replies under the posts of the last "
        "week; replies under an older post are not fetched.",
    },
    # The media library.
    "library_file_ids": {"hint": "GET /api/v1/media-library lists the library's files and their ids."},
    # A library write that deletes files, refused off REST; never on REST.
    "media_delete_in_app": {"hint": "Only the user sets this, in Postory's Media settings (media_settings_url)."},
    # No room: REST deletes library files itself (the API may).
    "media_library_full": {
        "hint": "Free room by deleting library files: POST /api/v1/media-library/delete (see first what it takes "
        "from posts with POST /api/v1/media-library/delete/preview), or in the Postory web app (library_url).",
    },
    "backdrop.image_not_found": {
        "hint": f"image_id is a library asset_id (GET /api/v1/media-library) or a draft's media_id ({_DRAFT}).",
    },
    "backdrop.background_required": {
        "hint": "background: an element's slug (GET /api/v1/elements; the brand ones are category brand), a library "
        "image's id (GET /api/v1/media-library) or a ready-made preset:<name>.",
    },
    "backdrop.background_which": {
        "hint": "Send it again with background set to one of images: the one that is the background.",
    },
    "draft_media_ids": {"hint": f"{_DRAFT} lists a draft's attachments: parts[n].media[].id."},
    # `tools_post_media._postory_post_hint`: a draft's id sent to the archive's media read.
    "postory_post_id.get_post_media": {
        "hint": f"That id is a Postory post (a draft or a scheduled post), not one from the account's archive: {_DRAFT} lists "
        "its media with each file's url.",
    },
}

#: An answer's ``next`` names the operation to call next — on MCP its tool
#: (a fixed id we set, never user text), on REST its route. ``{run_id}`` is
#: filled from the same dict's ``run_id``.
REST_NEXT: dict[str, str] = {
    "get_import_run": "GET /api/v1/imports/{run_id}",
    "get_image_generation": "GET /api/v1/images/{generation_id}",
    "get_video_generation": "GET /api/v1/videos/{generation_id}",
    "get_generation": _GENERATION,
    "get_voice_profile": _VOICE,
    "attach_media_from_library": "POST /api/v1/drafts/{post_id}/media/from-library",
    "schedule_draft": "POST /api/v1/drafts/{post_id}/schedule",
    "save_element": "POST /api/v1/elements",
    "list_accounts": "GET /api/v1/accounts",
    # A retired parameter's replacement (``errors.refuse_retired``'s ``use_tool``).
    "start_import": _START_IMPORT,
    "answer_replies": _REPLIES,
}

#: The dict fields a REST sentence may fill in (our own ids, never user text).
_ID_FIELDS = ("post_id", "task_id", "scheduled_post_id", "media_id", "run_id", "generation_id", "id")
#: Counts it may fill in, and ``{platform}`` — the node's platform slug, named
#: as MCP's own note names it (``mcp.accounts.platform_name``).
_COUNT_FIELDS = ("published_part_count", "part_count", "limit")
#: Our own enum values it may fill in, lower-cased (a rate limit's class and window).
_WORD_FIELDS = ("rate_class", "window")


def _fill(text: str, node: dict) -> str:
    for name in _ID_FIELDS:
        value = node.get(name)
        if isinstance(value, str) and value:
            text = text.replace("{" + name + "}", value)
    for name in _COUNT_FIELDS:
        value = node.get(name)
        if isinstance(value, int) and not isinstance(value, bool):
            text = text.replace("{" + name + "}", str(value))
    for name in _WORD_FIELDS:
        value = node.get(name)
        if isinstance(value, str) and value:
            text = text.replace("{" + name + "}", value.lower())
    works_with = node.get("works_with")
    if "{works_with}" in text and isinstance(works_with, list) and works_with:
        from app.mcp.networks import names

        text = text.replace("{works_with}", names([str(p) for p in works_with], "and"))
    platform = node.get("platform")
    if "{platform}" in text and isinstance(platform, str) and platform:
        from app.mcp.accounts import platform_name

        text = text.replace("{platform}", platform_name(platform))
    if "{network}" in text and isinstance(platform, str) and platform:
        text = text.replace("{network}", platform)  # a route segment: the slug itself
    return text


def _rewrite(node: dict) -> dict:
    out = {key: rest_text(value) for key, value in node.items()}
    # `tools_post_media.add_media_note`: how an AI app shows a picture in its chat; an API client has the urls.
    out.pop("media_note", None)
    route = REST_NEXT.get(node.get("next")) if isinstance(node.get("next"), str) else None
    if route:
        out["next"] = _fill(route, node)
    if isinstance(node.get("use_tool"), str):
        # A refusal's replacement TOOL is a route on REST (``use_route``).
        out.pop("use_tool")
        replacement = REST_NEXT.get(node["use_tool"])
        if replacement:
            out["use_route"] = _fill(replacement, node)
    for id_key, fields in (("hint_id", ("hint", "note", "write_choice", "fetch_hint")), ("message_id", ("message",))):
        entry = REST_TEXT.get(node.get(id_key)) if isinstance(node.get(id_key), str) else None
        if not entry:
            continue
        for field in fields:
            if field in out and field in entry:
                out[field] = _fill(entry[field], node)
                if field == "hint" and node.get(id_key) == "refresh_running":
                    # MCP's hint leads with the age sentences (archive_freshness):
                    # keep them, rebuilt from the block's fields.
                    from app.mcp.archive_freshness import age_lead

                    lead = age_lead(node)
                    if lead:
                        out[field] = f"{lead} {out[field]}"
    return out


def rest_text(value: Any) -> Any:
    """``value`` (a JSON-ready answer or problem body) with every marked
    sentence in its REST wording; anything else as is."""
    if isinstance(value, dict):
        return _rewrite(value)
    if isinstance(value, list):
        return [rest_text(item) for item in value]
    return value


__all__ = ["REST_NEXT", "REST_TEXT", "rest_text"]

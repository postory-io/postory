"""The REST sentences of the operations put on ``/api/v1`` — the
refresh behind the import routes, retired imports, images, the writing-profile
rebuild, reply batches, slots and generations, videos: their quote → token steps and
the runs they start. Split out of ``v1_rest_text`` (its 500-line cap);
``REST_TEXT`` there merges :data:`OPERATION_TEXT`, and the
rules of that module's docstring hold here.
"""

from __future__ import annotations
from app.edition_text import sold

_REPLIES = "POST /api/v1/replies"
_IMPORT_QUOTE = "POST /api/v1/imports/quote"
_START_IMPORT = "POST /api/v1/imports"
_GENERATE = "POST /api/v1/generations"
_GENERATION = "GET /api/v1/generations/{generation_id}"
_IMAGE_QUOTE = "POST /api/v1/images/quote"
_START_IMAGE = "POST /api/v1/images"
_VIDEO_QUOTE = "POST /api/v1/videos/quote"
_START_VIDEO = "POST /api/v1/videos"
_UPSCALE_QUOTE = "POST /api/v1/videos/upscale/quote"
_START_UPSCALE = "POST /api/v1/videos/upscale"
_CHANGE_QUOTE = "POST /api/v1/videos/change/quote"
_START_CHANGE = "POST /api/v1/videos/change"
_RUN = "GET /api/v1/imports/{run_id}"
_VOICE = "GET /api/v1/insights/voice-profile"
_VOICE_QUOTE = "POST /api/v1/insights/voice-profile/quote"
_START_VOICE = "POST /api/v1/insights/voice-profile/refresh"
#: The refresh product: MCP's import tools are these routes.
_RETIRED_IMPORT = (
    f"Full imports are retired: {_START_IMPORT} refreshes the account as a whole, and "
    f"{_IMPORT_QUOTE} without counts shows the price."
)
_RETIRED_POST_IDS = (
    f"One post's replies are no longer fetched alone: {_START_IMPORT} without post_ids refreshes the account, "
    "comments under the last week's posts included."
)


OPERATION_TEXT: dict[str, dict[str, str]] = {
    # The operations MCP put on /api/v1 (imports, slots,
    # the replies to answer, Studio).
    # The refresh behind the import routes.
    "refresh_price": {
        "note": f"{_START_IMPORT} refreshes this account for the price; until cached_until it returns the data "
        "already refreshed at no charge. Reads of data older than an hour refresh it the same way, stated in "
        "their answer.",
    },
    "refresh_running_start": {
        "note": f"A refresh is under way{sold(' and holds 1 credit, charged only if the data lands')}; this answer is the "
        f"archive before it. {_RUN} shows what landed{sold(' and the credits charged')}.",
    },
    "refresh_cancel_requested": {
        "note": "Cancel requested: the refresh stops at its next page, keeps what it saved and charges 0 "
        f"credits. A run on its last step may land first; {_RUN} shows how it landed and what it cost.",
    },
    "import_retired": {
        "message": f"Full imports are retired: Postory refreshes an account as a whole — "
        f"{_START_IMPORT} without mode.",
    },
    "autoupdate_retired": {
        "message": "Automatic updates are retired: nothing refreshes an account in the background. "
        f"{_START_IMPORT} refreshes it{sold('')}, and a read of data older than an hour refreshes it"
        f"{sold('')}.",
    },
    **{
        f"retired.preflight_import.{name}": {"message": _RETIRED_IMPORT}
        for name in ("posts_count", "replies_count", "received_replies_count")
    },
    "retired.preflight_import.post_ids": {"message": _RETIRED_POST_IDS},
    "retired.start_import.post_ids": {"message": _RETIRED_POST_IDS},
    "retired.start_import.confirmation_token": {
        "message": f"Confirmation tokens are retired: {_START_IMPORT} without a token refreshes the account for "
        "1 credit.",
    },
    "image_quote": {
        "note": f"Show the user the price; call {_START_IMAGE} with only this confirmation_token after their "
        "explicit yes.",
    },
    "image_token_expired": {
        "message": f"This confirmation is expired or already used. Call {_IMAGE_QUOTE} for a new price and show "
        "it to the user.",
    },
    "image_token_mismatch": {
        "message": f"That confirmation was issued for a different request. Call {_IMAGE_QUOTE} for this one.",
    },
    "image_quote_changed": {
        "message": "The price of this image changed after the quote, so nothing was started. Call "
        f"{_IMAGE_QUOTE} for the new price.",
    },
    # AI videos (`video_ops`).
    "video_quote": {
        "note": "Show the user the price and how long it takes (`takes`); call "
        f"{_START_VIDEO} with only this confirmation_token after their explicit yes.",
    },
    "video_token_expired": {
        "message": f"This confirmation is expired or already used. Call {_VIDEO_QUOTE} for a new price and show "
        "it to the user.",
    },
    "video_token_mismatch": {
        "message": f"That confirmation was issued for a different request. Call {_VIDEO_QUOTE} for this one.",
    },
    # Recreate in 1080p (`upscale_ops`).
    "upscale_quote": {
        "note": "Show the user each upscaler's price and time; call "
        f"{_START_UPSCALE} with only this confirmation_token after their explicit yes (another upscaler: "
        f"{_UPSCALE_QUOTE} again with it). With split_note, first tell the user what it says.",
    },
    "upscale_token_expired": {
        "message": f"This confirmation is expired or already used. Call {_UPSCALE_QUOTE} for a new price and show "
        "it to the user.",
    },
    "upscale_token_mismatch": {
        "message": f"That confirmation was issued for a different upscale. Call {_UPSCALE_QUOTE} for this one.",
    },
    "upscale_quote_changed": {
        "message": "The price of this upscale changed after the quote, so nothing was started or charged. Call "
        f"{_UPSCALE_QUOTE} for a new price.",
    },
    # Change in a video (`change_ops`).
    "change_quote": {
        "note": "Show the user the price and time; call "
        f"{_START_CHANGE} with only this confirmation_token after their explicit yes (other words, photos or "
        f"model: {_CHANGE_QUOTE} again).",
    },
    "change_token_expired": {
        "message": f"This confirmation is expired or already used. Call {_CHANGE_QUOTE} for a new price and show "
        "it to the user.",
    },
    "change_token_mismatch": {
        "message": f"That confirmation was issued for a different change. Call {_CHANGE_QUOTE} for this one.",
    },
    "change_quote_changed": {
        "message": "The price of this change moved after the quote, so nothing was started or charged. Call "
        f"{_CHANGE_QUOTE} for a new price.",
    },
    "video_quote_changed": {
        "message": "The price of this video, a photo of it or its draft changed after the quote, so nothing "
        f"was started or charged. Call {_VIDEO_QUOTE} for a new price.",
    },
    "video_too_many_running": {
        "message": "{limit} videos of this account are being made already. Start this one when one of them is "
        "done (GET /api/v1/videos/{generation_id}).",
    },
    # The writing-profile rebuild (`voice_refresh_ops`).
    "voice_quote": {
        "note": f"Show the user the price and what the rebuild replaces; call {_START_VOICE} with only this "
        "confirmation_token after their explicit yes.",
    },
    "voice_already_running": {
        "note": f"A rebuild of this account's writing profile is already running; {_RUN} follows it. Nothing "
        "was started or charged.",
    },
    "voice_running": {
        "note": f"The rebuild is running{sold(' and holds 1 credit, charged only if a profile is built')}; {_RUN} "
        "follows it.",
    },
    "voice_built": {"note": f"The writing profile was rebuilt; {_VOICE} reads it."},
    "voice_needs_posts": {
        "message": "This account has fewer posts with text in Postory than a writing profile needs (posts, "
        f"min_posts). {_START_IMPORT} refreshes its posts from the network.",
    },
    "voice_token_expired": {
        "message": f"This confirmation is expired or already used. Call {_VOICE_QUOTE} for a new price and show "
        "it to the user.",
    },
    "voice_token_mismatch": {
        "message": f"That confirmation was not issued to this API key for a writing-profile rebuild. Call "
        f"{_VOICE_QUOTE} for one.",
    },
    "voice_quote_changed": {
        "message": "The price of a writing-profile rebuild changed after the quote, so nothing was started. "
        f"Call {_VOICE_QUOTE} for the new price.",
    },
    # Only answer_replies spends a batch token (confirm_store.spend_token).
    "batch_token_kind": {
        "message": f"That token is not a batch token for {_REPLIES}. Send the answers to {_REPLIES} without a "
        "token for their preview, or use the token where it came from.",
    },
    "batch_token_expired": {
        "message": f"This batch token is expired, already used, or not approved yet. Send the answers to "
        f"{_REPLIES} without a token again for a new preview.",
    },
    "batch_token_mismatch": {
        "message": f"That token was issued for a different batch. Send these answers to {_REPLIES} without a "
        "token for their own preview.",
    },
    "slots_after_horizon": {
        "message": "after must be within 30 days from now: POST /api/v1/drafts/{post_id}/schedule only accepts "
        "times inside that window.",
    },
    "replies_to_answer": {
        # Every REST caller is a key, and the key is the consent.
        "note": f"Draft one answer per reply, in the style of that reply's examples. To send them, call {_REPLIES} "
        "with items of {reply_to, text} (reply_to = the item's id) and no token: it sends nothing and returns the "
        f"price. Then call {_REPLIES} again with its confirmation_token: an API key needs no approval and no yes. "
        "A refused item has a reply_url to post it by hand; one with no reply_url is answered in the user's "
        "notifications.",
    },
    "generation_media": {
        "hint": "Each `media` item is a public https:// link to the file itself or a media library id "
        "(GET /api/v1/media-library); POST /api/v1/media-library/upload puts a file there.",
    },
    "generation_open": {
        "note": f"Postory is still writing; read it with {_GENERATION}. Nothing runs or is charged twice.",
    },
    "generation_saved": {
        "note": "Saved as shown. PATCH /api/v1/drafts/{post_id} changes the text; POST "
        "/api/v1/drafts/{post_id}/schedule schedules or queues a draft.",
    },
    "generation_question": {
        "note": "No draft was saved and no text was charged: `message` is Postory's reply. Answer it with "
        f"{_GENERATE}, `reply_to` this generation_id.",
    },
}

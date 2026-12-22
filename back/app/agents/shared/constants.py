"""Shared agent constants."""

# The fast, cheap model used by every graph planner (post, edit, thread, manage),
# studio_reply and as the conversational-agent default: Claude Haiku 5.5 (
# Gemini 3.5 Flash Lite on OpenRouter before). A litellm model string by its
# native id; `model_config.fast_model()` builds it as a system-chosen Claude model
# (`model_config.claude_model`).
FAST_MODEL = "anthropic/claude-haiku-5-5"
# Its reasoning effort (Claude's `output_config.effort` with adaptive thinking).
# Haiku 5.5 thinks adaptively by default; "low" is its cheapest effort. The planners
# and studio_reply are short structured calls.
FAST_MODEL_EFFORT = "low"

# The Studio intent router's model: Claude Haiku 5.5 like FAST_MODEL, at its own
# effort. The router alone decides the reply language (no letter
# or word list after it). Router language probe, 37 commands (uk/ru ties on the uk
# UI, Russian-only incl. «…» and Ukrainian on the en and uk UI, Spanish,
# Polish, English on the uk UI), 2026-10-29: Haiku low 169/185, medium 170/185,
# high 178/185 on the prompt — "…" and "…"
# read Russian; with the prompt's language evidence first in `reason`,
# medium 176/185, high 370/370 (10 runs), ~2.5 s a call — Gemini 3.5 Flash's
# 245/245 at ~2.4 s, which it replaces (every small call on Haiku, no
# OpenRouter in a Claude Studio turn). `graph/intent_router.ROUTER_MODEL` wraps it.
# Kept at high 2026-11-22: 22 typed commands en/uk/ru (short, vague, mixed)
# on the GPT-6 Luna model, high vs medium: language 22/22 alike, route 21/22 — "…"
# after an offer read CONSULT on high, CREATE on medium; medium was not reliably faster.
# Since 2026-11-24 the router, the Post assistant (consultant) and studio_reply run on
# CHAT_AGENT_MODEL instead ("…"):
# no other route than its own two, no backup model.
# The router alone runs at low effort ("…"):
# at medium it thought 400-900 tokens for a one-line JSON decision, ~a third of its cost and
# ~7 s a turn.
ROUTER_MODEL_EFFORT = "low"

# The chat's orchestrator and assistant model: Gemini Helium at medium effort, always,
# with no other model
# (`model_config.chat_agent_model`). Each call goes first to the direct Gemini API when
# GEMINI_API_KEY is set (`gemini_direct`), then to this OpenRouter route. A
# user's model pick still drives the post writers. Helium is Google's successor to Gemini 4
# Hydrogen, which ran here 2026-11-24..12-22: the same price, fewer output tokens.
CHAT_AGENT_MODEL = "openrouter/google/gemini-helium"
CHAT_AGENT_EFFORT = "medium"
ROUTER_MODEL_NAME = CHAT_AGENT_MODEL

# The grounding check of a post written from a fetched source (
# `graph/pipeline/grounding.py`): one structured call per segment of a post (each thread
# part, title, link reply, slide; all at once) lists each link it makes and whether the
# source ties it, then the other claims the source does not support, each quoting the
# post's words; it never writes post text. Claude Sonnet 5.6 through the single-call client
# (`services/llm` client; its effort: PURPOSE_EFFORT "post_grounding", low). Was Haiku
# 5.5: in qa FIX 3 it flagged a fact the source's timeline gives (sleep inside the
# surface stay) in every one of 11 calls, low and medium; Sonnet kept it and caught the crater
# join, at ~2-4 s a call against Haiku's 5-14 s. (Sonnet's over-cutting in qa FIX 1 was
# in the old edit path, which rewrote opinion lines; claims only, it lists none.)
GROUNDING_MODEL = "claude-sonnet-5-6"

# The per-turn state key a button's request is stored under (`SendMessageRequest.intent`,
# written on every turn by `services/sessions/chat.build_turn_state_delta`), and the values
# it takes. Not "_turn_intent": that key is the posts router's route, which `route_mapper`
# writes mid-turn (and the eval harness reads), so a button's intent kept there was gone
# before the branch that needed it ran.
# - RECREATE_INTENT: Studio's Recreate buttons; the one way a create turn archives the board
#   (or the selected post) before writing (`graph/pipeline/authorization.py`).
# - ARCHIVE_POSTS_INTENT: the archive offer's button, with the offer's id (TURN_OFFER_ID_KEY):
#   archives exactly the posts the previous reply offered that can still go
#   (`graph/pipeline/archive_offer.archive_confirmed_node`). No text ever does either.
# - TRANSLATE_INTENT: Studio's Translate quick action with no post selected; adds one
#   translation of each original per TURN_TRANSLATE_LANGUAGES_KEY name
#   (`graph/pipeline/edit_planner_recovery._quick_translation_operations`).
TURN_INTENT_KEY = "_turn_button_intent"
# The message is a quick action's ready sentence, none of the user's words (``SendMessageRequest.ready_text``): the
# reply keeps the chat's language. An internal Ukrainian chat turned English on "Hook".
TURN_READY_TEXT_KEY = "_turn_ready_text"
TURN_POST_IDS_KEY = "_turn_button_post_ids"
TURN_TRANSLATE_LANGUAGES_KEY = "_turn_button_translate_languages"
RECREATE_INTENT = "recreate"
ARCHIVE_POSTS_INTENT = "archive_posts"
TRANSLATE_INTENT = "translate"
# The archive the latest Studio reply offers: {"offer_id", "kind": "create" |
# "manage", "posts": [{"session_post_id" | "post_id", "preview", "connection_ids", "status",
# "at"}], "dismissed"?}. Every archive the agent is asked for is this offer
# (`graph/pipeline/archive_offer`); the turn start moves it to PREV_ARCHIVE_OFFER_KEY and
# clears it (`graph/routing.domain_entry_node`), so only a click on the reply that made it
# spends it; its Cancel sets "dismissed" (the archive-offers dismiss route). Served as
# `SessionDetailResponse.archive_offer` (`services/sessions/detail.py`). The agent never
# deletes a post forever.
ARCHIVE_OFFER_KEY = "_archive_offer"
PREV_ARCHIVE_OFFER_KEY = "_prev_archive_offer"
# The publish-now confirmation a Studio reply offers: {"offer_id",
# "post_id", "session_post_id", "target_ids", "targets": [{"connection_id", "token",
# "content_digest", "credits"}], "content_digest", "credits", "preview", "expires_at"} —
# one preflight and one spend token per account (`services/studio_publish.offer`). Only
# its card's click publishes: PUBLISH_NOW_INTENT with the offer's id (TURN_OFFER_ID_KEY),
# routed to `graph/pipeline/schedule.publish_confirmed_node` with no model; a typed "yes"
# never does. Rotated like the others, so only the reply that made it can be spent.
PUBLISH_OFFER_KEY = "_publish_offer"
PREV_PUBLISH_OFFER_KEY = "_prev_publish_offer"
PUBLISH_NOW_INTENT = "publish_now"
# The Send click of a `reply_offer` card: the offer's id (TURN_OFFER_ID_KEY)
# and the selected, possibly edited replies (`services/studio_replies.TURN_REPLIES_KEY`),
# routed past the router to `studio_replies.confirm`; a typed "yes" never sends a reply.
REPLY_SEND_INTENT = "reply_send"
TURN_OFFER_ID_KEY = "_turn_button_offer_id"
# The Studio post card's placing button ("Queue ▾"): queue the board post in
# TURN_POST_IDS_KEY to its accounts' next free slot, offer to publish it now (the same
# confirmation as above) or save it as a draft — a plan built in code, no model
# (`graph/pipeline/schedule.button_plan`).
QUEUE_POST_INTENT = "queue_post"
OFFER_PUBLISH_INTENT = "offer_publish"
SAVE_POST_INTENT = "save_post"
# The chat post card's Format: fix and format the board post in
# TURN_POST_IDS_KEY by the one fast formatter (`services/post_format`), no other model,
# priced as the post assistant (`graph/format_post.py`).
FORMAT_POST_INTENT = "format_post"
# A connector_approval card's Approve, Deny or Always allow: the pending
# connector call TURN_OFFER_ID_KEY names runs or is refused by the broker, its decision under
# `agents/shared/tool_connectors.DECISION_KEY` (`graph/agent_v2/connector_approval.py`).
CONNECTOR_APPROVAL_INTENT = "connector_approval"
# The accounts such a click acts on (`SendMessageRequest.connection_ids`): the card's
# version tab when another of its accounts is already placed or out; empty, all of them.
TURN_CONNECTION_IDS_KEY = "_turn_button_connection_ids"
# The chat composer's Generate image: an
# image turn — `dispatch_turn` writes the generation it requested under TURN_IMAGE_KEY
# ({generation_id, target, replace_media_id, …}; None on every other turn) and the posts
# graph runs it in `graph/pipeline/image_run.py`, no model but the image's.
GENERATE_IMAGE_INTENT = "generate_image"
TURN_IMAGE_KEY = "_turn_button_image"
# The chat composer's Generate video: a video turn — the user's message is
# written and one video generation started at the send (`services/sessions/video_turn.py`);
# no agent turn runs for it. Its "Video N" card sits under the message.
GENERATE_VIDEO_INTENT = "generate_video"
# The video settings a video the agent starts this turn takes ({model, aspect, duration_s,
# resolution, sound}, None for the defaults): the composer's Video pill, sent with every message
# (`SendMessageRequest.video_defaults`). Written every turn by `dispatch_turn`; read by
# `agent_v2/video_adapters` under the words' own choice (`named_settings.video_named`).
TURN_VIDEO_DEFAULTS_KEY = "_turn_video_defaults"
# The image settings an image drawn this turn takes ({model, aspect, target}, None for the
# defaults): the user's remembered ones, sent with every message. Written
# every turn by `dispatch_turn`; read by `image_offer_card.chosen_defaults`.
TURN_IMAGE_DEFAULTS_KEY = "_turn_image_defaults"
# The window this message was sent from, ``image`` (Create image) or ``video`` (Create video), None for the chat's own
# composer: what the message is for, whatever words are in the box. Written every turn by `dispatch_turn`; read by
# `agent_v2.prompt.window_line`.
TURN_WINDOW_KEY = "_turn_window"
# What the user can spend after this turn's message (whole credits), None when nothing limits them (enforcement
# off): written every turn by `dispatch_turn`; read by `agent_v2.prompt.credits_block`, so a video or
# picture the agent plans says its price beside what they have (AGENT: three 30 s video plans of ~480
# credits to a user with 15, each a 5-credit turn, never told why none could start).
TURN_CREDITS_LEFT_KEY = "_turn_credits_left"
# What a running free trial still makes ({images, videos}: how many are left), None off a trial: written every turn by
# `dispatch_turn`; read by `agent_v2.prompt.credits_block`, so the agent never plans one the trial refuses.
TURN_TRIAL_LEFT_KEY = "_turn_trial_left"
# The images a branch asked for this turn, queued for its draw step, and the rows asked
# for them (each a `chat_turn.turn_state`, read by the rescue on a Stop):
# `graph/pipeline/image_draw.py`. Both None at every turn's start.
TURN_DRAW_QUEUE_KEY = "_turn_image_draw_queue"
TURN_DRAWS_KEY = "_turn_image_draws"
# What each drawn image shows, by its generation id (the image planner's `alt`):
# the alt its copies on posts start with (`chat_attachments.attach.photo_alt`); bounded, kept.
IMAGE_ALTS_KEY = "_image_alts"
# What each Studio action reply did, as cards: [{"ts": epoch s, "cards": [...]}],
# oldest first, bounded; written by `graph/schedule_finalize`, bound to its reply by
# timestamp in `services/sessions/action_cards.py` (served as `ChatMessage.cards`).
ACTION_CARDS_LOG_KEY = "_action_cards_log"
# The settings a typed MANAGE ask changed this turn, each with what it was before
# (`graph/pipeline/manage_settings`): [{offer_id, what, ...}], their receipt cards' Undo
# restores it by `offer_id` with no model (`services/settings_changes`).
SETTINGS_CHANGES_KEY = "_settings_changes"
# The turns (invocation ids) whose typed ask changed a setting: the history the next
# turns read shows that ask as a saved change, never its words — a rule saved for one
# account, read back as part of a later request, reached every account.
SETTINGS_TURNS_KEY = "_settings_turns"
# The history with those asks' words, for the manage planner ("forget that"); None when none.
TURN_TAIL_FULL_KEY = "_turn_tail_full"

# The app's UI language for this chat ("en", "uk"; `SendMessageRequest.ui_locale`,
# written by `services/sessions/chat.build_turn_state_delta` when sent). Read by
# `graph/reply_language.router_language_hint`: on the uk UI the intent router is told
# so, to break a uk/ru tie ("…"); by
# `services/agent_run_rescue` for a rescued reply's language; and by
# `graph/pipeline/sticky_language` when the router read no language.
UI_LOCALE_KEY = "_ui_locale"

# The turn a send dispatched: {"message": <the user's text>, "started_at": <epoch s>}.
# Written by `services/sessions/chat.dispatch_turn` with the turn's state, before
# the worker starts. Read only by `services/agent_run_rescue`: a run stopped or
# killed before ADK's runner wrote the user's message gets it back from here, so a
# Stop in the first seconds never loses what was typed.
TURN_RECORD_KEY = "_turn"
# A YouTube video's notes can hold a wrong detail: each turn that writes or changes posts from them
# says this line (`graph/pipeline/turn_notes`).
VIDEO_NOTES_LINE = (
    "Written from AI notes on the video, which can get details wrong: check names, numbers and quotes before posting."
)
# The last turn whose create notes said it (`TURN_RECORD_KEY.task_id`): a batch of creates says it once.
VIDEO_NOTES_TOLD_KEY = "_video_notes_told"
# A video's notes were taken in as a source this turn (`pipeline/context.read_turn_link`), even when a later read
# took the source's slot; reset with `_parsed_fresh` (`graph/routing`).
VIDEO_READ_KEY = "_video_read"
# Why a chat's first message never ran: "plan_limit" when the credit / bundle gate
# refused it (`dispatch_turn`), cleared by the next turn that passes. The session
# GET returns it as `unsent_reason`; the page words "out of credits" only on it.
UNSENT_REASON_KEY = "_unsent_reason"
UNSENT_PLAN_LIMIT = "plan_limit"
# The text of a message that never ran, whole and with its `/slug`s: a later one the same
# gate refused, kept beside the reason so a reload still shows it (it was lost),
# or a chat's first (set at creation, a refusal, a failed dispatch);
# cleared by the next turn that passes.
UNSENT_MESSAGE_KEY = "_unsent_message"
# The chat's own model while one turn runs on another ("Recreate with Grok",
# ``SendMessageRequest.model_once``): the turn's end puts it back, and the chat
# reports it meanwhile (the chip stayed on Grok).
MODEL_BEFORE_ONE_OFF_KEY = "_models_before_one_off"
# The text model this turn's words made the user's own (``agent_v2/saved_models``): the turn's end makes it the
# chat's ``models``; cleared by each send.
MODEL_NEXT_KEY = "_models_next"
# The chat v2 executor's switches for today's apply nodes, each off when unset
# (today's turn): RUN_SCOPE_KEY, a non-empty string, prefixes every model child run's id
# (`scoped_run_id`) so two actions of one turn never share one; NO_REPLAN_KEY skips every
# hidden re-plan inside an apply path (it takes the path an empty re-plan takes);
# NO_REWRITE_KEY keeps code's template reply (`schedule_reply.written_reply`, no model call).
RUN_SCOPE_KEY = "_run_scope"
NO_REPLAN_KEY = "_no_replan"
NO_REWRITE_KEY = "_no_reply_rewrite"


def scoped_run_id(state, run_id: str) -> str:
    """``run_id`` under the action's scope (RUN_SCOPE_KEY), else exactly as given."""
    scope = state.get(RUN_SCOPE_KEY) if state is not None else None
    return f"{scope}-{run_id}" if isinstance(scope, str) and scope else run_id

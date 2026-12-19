import type { IntlShape } from "react-intl"
import { ApiError } from "@/services/api"
import { MAX_SKILLS_PER_MESSAGE } from "@/types/skill"
import { MAX_CHAT_PHOTOS } from "./attachments/chatPhotoRefusal"
import { MAX_CHAT_MESSAGE_CHARS, chatMessageTooLongText, isMessageTooLongRefusal } from "./chatMessageLimit"

/**
 * A chat turn the server refused because this chat still has one in flight — or a
 * stopped one is still closing its turn (`back/app/services/coded_http_error.py`).
 */
export const CHAT_GENERATING = "chat_generating"

/**
 * The page's own refusal of a send while this chat's turn is still running: the
 * composer keeps the text and says so, the same line as the server's
 * `chat_generating` — a send is never dropped in silence.
 */
export class ChatTurnBusy extends Error {
  readonly code = CHAT_GENERATING
  constructor() {
    super("chat turn still running")
    this.name = "ChatTurnBusy"
  }
}

/**
 * Failed sends the chat already shows as a "Not sent." bubble (with Try again and Edit):
 * the composer neither takes the text back nor toasts beside it. Marked by the chat
 * hook on the error object it throws (`markShownInChat`), never read from its words.
 */
const shownInChat = new WeakSet<object>()

export function markShownInChat(err: unknown): void {
  if (typeof err === "object" && err !== null) shownInChat.add(err)
}

export function isShownInChat(err: unknown): boolean {
  return typeof err === "object" && err !== null && shownInChat.has(err)
}

function codeOf(err: unknown): string | null {
  return err instanceof ApiError || err instanceof ChatTurnBusy ? err.code : null
}

/** The chat-turn refusals (409) the server names by code; each has its own line. */
const CHAT_TURN_CODES = new Set(["chat_limit_reached", CHAT_GENERATING, "save_in_progress"])

/** Whether `err` is one of the coded chat-turn refusals, by its code. */
export function isChatTurnRefusal(err: unknown): boolean {
  const code = codeOf(err)
  return code !== null && CHAT_TURN_CODES.has(code)
}

/**
 * Why the server refused the message itself (its length, with its elements put in
 * too, its skills, or its photos with its items' pictures): the words to change it by, null for any other error.
 */
export function messageRefusalText(err: unknown, formatMessage: IntlShape["formatMessage"]): string | null {
  // A message over the length limit the composer let through (another tab, an older page): the same reason it shows.
  if (isMessageTooLongRefusal(err)) return chatMessageTooLongText(formatMessage)
  switch (codeOf(err)) {
    // A deleted document: a Retry is refused the same way; the composer gets it back to remove.
    case "chat_document_unavailable":
      return formatMessage({ id: "chat.attach.document_unavailable_toast", defaultMessage: "A document in this message is no longer available. Remove it and try again." })
    case "element_message_too_long":
      return formatMessage(
        { id: "elements.message_too_long", defaultMessage: "With its elements this message is over {max, number} characters. Use fewer items or shorten it." },
        { max: MAX_CHAT_MESSAGE_CHARS },
      )
    case "skill_limit_reached":
      return formatMessage(
        { id: "chat.input.skill_limit_toast", defaultMessage: "Up to {max} skills per message, counting those your elements add. Remove some to send it." },
        { max: MAX_SKILLS_PER_MESSAGE },
      )
    case "element_too_many_photos": {
      const { limit, count } = (err as ApiError).body ?? {}
      return formatMessage(
        { id: "elements.too_many_photos", defaultMessage: "Up to {max} photos per message, counting element images{count, select, none {} other { (this one has {count})}}. Remove photos or name fewer items." },
        { max: typeof limit === "number" ? limit : MAX_CHAT_PHOTOS, count: typeof count === "number" ? String(count) : "none" },
      )
    }
    default:
      return null
  }
}

/** Whether `err` refuses the message itself: sent again unchanged, it would be refused the same way. */
export function isMessageRefusal(err: unknown): boolean {
  // A switched-off subscription model too: a Retry would be refused the same way until it is turned on.
  return isMessageTooLongRefusal(err) || ["element_message_too_long", "skill_limit_reached", "element_too_many_photos",
    "local_subscription_disabled", "chat_document_unavailable"].includes(codeOf(err) ?? "")
}

/**
 * The toast for a failed send, quick action or regenerate: the refusal's machine
 * `code` picks the catalogue line, never the words of its `detail`;
 * anything uncoded is the generic error.
 */
export function chatSendErrorMessage(err: unknown, formatMessage: IntlShape["formatMessage"]): string {
  const refusal = messageRefusalText(err, formatMessage)
  if (refusal) return refusal
  switch (codeOf(err)) {
    case "chat_limit_reached":
      return formatMessage({ id: "chat.input.conflict_toast", defaultMessage: "You have 3 chats working at once. Send this when one finishes." })
    case CHAT_GENERATING:
      return formatMessage({ id: "chat.input.generating_toast", defaultMessage: "This chat is still finishing its last reply. Try again in a moment." })
    case "save_in_progress":
      return formatMessage({ id: "chat.input.save_in_progress_toast", defaultMessage: "Saving your last change. Try again in a moment." })
    case "chat_photo_unavailable":
      return formatMessage({ id: "chat.attach.unavailable_toast", defaultMessage: "A photo in this message is no longer available. Remove it and try again." })
    case "local_subscription_disabled":
      return formatMessage({ id: "chat.input.subscription_off_toast", defaultMessage: "This chat's model runs on a subscription that's switched off. Turn it on in Settings > General, or pick another model." })
    case "recreate_several_selected":
      return formatMessage({ id: "chat.input.recreate_several_toast", defaultMessage: "Several posts are selected. Name the posts to recreate in your message." })
    default:
      return formatMessage({ id: "chat.input.error_toast", defaultMessage: "Something went wrong, please try again." })
  }
}

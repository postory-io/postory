import type { IntlShape } from "react-intl"
import { ApiError } from "@/services/api"

/** The longest chat message the server takes (`MAX_CHAT_MESSAGE_CHARS`, back/app/schemas/session.py). */
export const MAX_CHAT_MESSAGE_CHARS = 50_000

/** From here on the composer's counter shows the limit beside the count. */
export const CHAT_MESSAGE_NEAR_LIMIT = 45_000

/**
 * A message over the limit is held in the composer. It counts UTF-16 units, as the box does:
 * never fewer than the server's code points, so a message held here is one it would refuse.
 */
export function isChatMessageTooLong(message: string): boolean {
  return message.trim().length > MAX_CHAT_MESSAGE_CHARS
}

/** Why the composer holds a message that long, in the reader's language. */
export function chatMessageTooLongText(formatMessage: IntlShape["formatMessage"]): string {
  return formatMessage(
    { id: "chat.input.too_long", defaultMessage: "Messages can be up to {max, number} characters. Shorten this one to send it." },
    { max: MAX_CHAT_MESSAGE_CHARS },
  )
}

/**
 * The server refused the message for its length: FastAPI's 422 whose structured error
 * says `string_too_long` on the body's `message` (read by type and field, never by its words).
 */
export function isMessageTooLongRefusal(err: unknown): boolean {
  if (!(err instanceof ApiError) || err.status !== 422) return false
  const errors = err.body?.detail
  if (!Array.isArray(errors)) return false
  return errors.some((e) => {
    if (typeof e !== "object" || e === null) return false
    const { type, loc } = e as { type?: unknown; loc?: unknown }
    return type === "string_too_long" && Array.isArray(loc) && loc[loc.length - 1] === "message"
  })
}

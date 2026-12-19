import type { IntlShape } from "react-intl"

import { chatSendErrorMessage } from "@/components/chat/chatSendError"
import { isLimitError } from "@/services/api"

import { aiImageFailureText } from "./aiImageText"
import { rateLimitedUntil, refusedStartCode } from "./useAiImageGeneration"

/**
 * Why a chat image turn was refused (the composer's image-mode Send, an offer
 * card's Generate), or null for a credit refusal: the app's limit dialog says it. `model` is the image model
 * asked for, `subscription` its subscription's name: a subscription's refusal names it.
 */
export function imageTurnRefusalText(err: unknown, intl: IntlShape, model?: string | null, subscription?: string | null): string | null {
  if (isLimitError(err)) return null
  const retryAt = rateLimitedUntil(err)
  if (retryAt !== undefined) return aiImageFailureText("rate_limited", intl, retryAt)
  const code = refusedStartCode(err)
  if (code) return aiImageFailureText(code, intl, undefined, model, subscription)
  return chatSendErrorMessage(err, intl.formatMessage)
}

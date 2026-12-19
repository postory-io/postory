import type { IntlShape } from "react-intl"

import { creditShortfall, type CreditShortfall } from "@/components/billing/creditShortfall"
import { ApiError, isLimitError, isLimitErrorDetail } from "@/services/api"
import { isEmailNotVerified } from "@/services/apiError"

/** The refusal's balance, price and gap when the request was refused for credits; null otherwise. */
export function assistantShortfall(err: unknown): CreditShortfall | null {
  return err instanceof ApiError && isLimitErrorDetail(err.detailData) ? creditShortfall(err.detailData) : null
}

/**
 * A local run's Claude or Codex subscription could not answer (logged out, its limit, the bridge down):
 * its `detail` is the line that says what to do. A developer machine's alone; production never sends it.
 */
const LOCAL_SUBSCRIPTION_REFUSED = "local_subscription_refused"

/**
 * The assistant's reply when its request fails, by the refusal's code:
 * out of credits, an unverified email (a retry can never pass), a local subscription's own line, or a plain failure.
 */
export function assistantErrorReply(formatMessage: IntlShape["formatMessage"], err: unknown): string {
  const shortfall = assistantShortfall(err)
  if (shortfall) {
    return formatMessage(
      {
        id: "composer.assistant.credits_short",
        defaultMessage: "This needs {cost, plural, one {# credit} other {# credits}} and you have {balance}.",
      },
      { cost: shortfall.cost, balance: shortfall.balance },
    )
  }
  if (isLimitError(err)) {
    return formatMessage({ id: "composer.assistant.out_of_credits", defaultMessage: "You're out of credits." })
  }
  if (isEmailNotVerified(err)) {
    return formatMessage({
      id: "composer.assistant.email_not_verified",
      defaultMessage: "Verify your email to use the assistant. Check your inbox for the verification link.",
    })
  }
  if (err instanceof ApiError && err.code === LOCAL_SUBSCRIPTION_REFUSED && err.detail) return err.detail
  return formatMessage({ id: "composer.assistant.failed", defaultMessage: "Sorry, I couldn't do that just now. Please try again." })
}

/**
 * The assistant's `reply_language` for the UI locale: its English name
 * ("es" → "Spanish"), so it answers in the UI language. English sends
 * nothing — the request, and so the prompt, stay as they were.
 */
export function assistantReplyLanguage(locale: string): string | undefined {
  if (!locale || locale.toLowerCase().startsWith("en")) return undefined
  try {
    const name = new Intl.DisplayNames(["en"], { type: "language" }).of(locale.split("-")[0])
    return name && name.toLowerCase() !== locale.toLowerCase() ? name : undefined
  } catch {
    return undefined
  }
}

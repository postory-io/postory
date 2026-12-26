"use client"

import { Zap } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { useCreditReturnPath } from "@/components/billing/CreditReturnScope"
import { chatShortfallMessage, creditShortfall, shortfallText } from "@/components/billing/creditShortfall"
import { biggerPlanOf, limitRefusalLine, planLimitMessage, trialLimitMessage } from "@/components/billing/limitMessage"
import { useNextStep } from "@/components/billing/plans/useNextStep"
import { usePaywallViewed } from "@/components/billing/usePaywallViewed"
import { formatCreditBalance } from "@/lib/creditBalance"
import { cn } from "@/lib/utils"
import type { LimitErrorDetail } from "@/services/api"

/**
 * Friendly, in-chat replacement for the generic red "Failed to send" bubble when
 * a message is blocked by a credit limit (HTTP 429). Explains why nothing was
 * generated and offers a buy-credits CTA — rendered in the accent color (not
 * destructive red) so it reads as an offer, not an error.
 *
 * An affordability refusal (`balance` + `cost` in the body) states those two
 * numbers instead of a "{current} / {limit} used" meter: the pair means
 * something else per backend writer, and a user with 5 credits read "5 / 10
 * credits used" before a 10-credit question. Its Buy credits opens
 * the picker on the pack that covers the gap. The backend's `upgrade_message`
 * is shown as sent (server copy is English), except the refusals worded from their
 * fields; the button is what gets this account past the limit (useNextStep).
 */

/** Human-readable noun for the limited metric, used in the notice copy. */
function metricLabel(intl: IntlShape, metric?: string): string {
  if (!metric) {
    return intl.formatMessage({ id: "chat.limit.metric_default", defaultMessage: "usage limit" })
  }
  if (metric === "credits") {
    return intl.formatMessage({ id: "chat.limit.metric_credits", defaultMessage: "credits" })
  }
  // A backend slug with no translation: words, never an identifier.
  return metric.replace(/_/g, " ")
}

/** Format an ISO datetime as a short, locale-aware date in UTC (or null). */
function formatResetAt(intl: IntlShape, resetAt?: string | null): string | null {
  if (!resetAt) return null
  const date = new Date(resetAt)
  if (Number.isNaN(date.getTime())) return null
  // reset_at is the UTC period boundary — format in UTC so it doesn't read a
  // day early/late in the viewer's timezone.
  return intl.formatDate(date, {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    year: "numeric",
  })
}

export function LimitNoticeBubble({ detail }: { detail: LimitErrorDetail }) {
  const intl = useIntl()
  const returnPath = useCreditReturnPath()
  const reset = formatResetAt(intl, detail.reset_at)
  const metric = metricLabel(intl, detail.metric)
  const isTrialLimit = detail.code === "trial_limit"
  const isPlanLimit = detail.code === "plan_limit"
  const next = useNextStep({ trialLimit: isTrialLimit, biggerPlan: biggerPlanOf(detail) })
  const known = isTrialLimit
    ? trialLimitMessage(intl, detail)
    : isPlanLimit
    ? planLimitMessage(intl, detail)
    : detail.reason === "out_of_credits"
      ? intl.formatMessage({ id: "billing.limit.out_of_credits", defaultMessage: "You're out of credits." })
      : chatShortfallMessage(intl, detail)
  // A message the server wrote already says what to do.
  // The server's sentence is English: another language reads ours, by the refusal's code and numbers.
  const ours = known || intl.locale.startsWith("en") ? null : limitRefusalLine(intl, detail)
  const message = known
    ? `${known} ${next.text}`
    : ours
    ? ours.closed ? ours.text : `${ours.text} ${next.text}`
    : ((intl.locale.startsWith("en") ? detail.upgrade_message : undefined) ??
      intl.formatMessage({ id: "chat.limit.run_out", defaultMessage: "You've run out of {metric}." }, { metric }))

  // With no plan and no credits a price is not theirs: the message says what comes with one.
  const short = creditShortfall(detail)
  const shortfall = short && next.kind === "plan_required" && short.balance <= 0 ? null : short
  // A meter needs a positive allowance: pay-as-you-go has none (limit 0), and
  // "0 / 0 credits used" says nothing.
  const showCounts =
    !shortfall &&
    !isTrialLimit &&
    !isPlanLimit &&
    typeof detail.current === "number" &&
    typeof detail.limit === "number" &&
    detail.limit > 0
  // TG-3f: once per bubble mounted.
  usePaywallViewed({
    surface: "chat_limit_notice",
    product: isTrialLimit || isPlanLimit ? "plan" : "chat",
    cost_credits: shortfall?.cost ?? null,
    balance_credits: shortfall?.balance ?? null,
    extra: { limit_code: detail.code, metric: detail.metric ?? null },
  })

  return (
    <div className="flex w-full justify-start mt-1">
      <div
        data-testid="chat-limit-notice"
        // Which server gate fired, free of the copy it renders. `sendMessage`
        // sets `suppressLimitHandler`, so this bubble — not the global
        // LimitReachedDialog — is what a chat 429 surfaces as.
        data-limit-code={detail.code}
        data-limit-metric={detail.metric}
        className={cn(
          "max-w-[88%] px-4 py-3",
          "rounded-xl border border-spot-text/40 bg-spot/[0.05]"
        )}
      >
        <div className="flex items-start gap-2">
          <Zap className="size-4 text-spot-text shrink-0 mt-0.5" />
          <div className="flex flex-col gap-2">
            <p className="text-base text-foreground">{message}</p>
            {(shortfall || showCounts || reset) && (
              <p className="text-xs text-muted-foreground">
                {shortfall && (
                  <span data-testid="chat-limit-shortfall">{shortfallText(intl, shortfall)}</span>
                )}
                {showCounts && (
                  <span>
                    {/* Credits get their own plural (uk "…"); a
                        pre-translated noun dropped into {metric} cannot agree.
                        The figures are written like the sidebar's balance
                        ("149,99" in uk); the plural reads the raw number. */}
                    {detail.metric === "credits"
                      ? intl.formatMessage(
                          {
                            id: "chat.limit.used_credits",
                            defaultMessage: "{current} / {limitText} {limit, plural, one {credit} other {credits}} used",
                          },
                          {
                            current: formatCreditBalance(intl, detail.current!),
                            limitText: formatCreditBalance(intl, detail.limit!),
                            limit: detail.limit,
                          },
                        )
                      : intl.formatMessage(
                          { id: "chat.limit.used", defaultMessage: "{current} / {limit} {metric} used" },
                          { current: detail.current, limit: detail.limit, metric },
                        )}
                  </span>
                )}
                {(shortfall || showCounts) && reset && <span> · </span>}
                {reset && (
                  <span>
                    {intl.formatMessage(
                      { id: "chat.limit.resets", defaultMessage: "Resets {date}" },
                      { date: reset },
                    )}
                  </span>
                )}
              </p>
            )}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {next.freeTrial && (
                <button
                  type="button"
                  data-testid="chat-limit-start-trial"
                  onClick={next.freeTrial.act}
                  className="tap-target inline-flex w-fit items-center gap-1 text-sm font-medium text-spot-text hover:underline"
                >
                  {next.freeTrial.label}
                </button>
              )}
              <button
                type="button"
                data-testid="chat-limit-buy-credits"
                data-next-step={next.kind}
                onClick={() => next.act({ neededCredits: shortfall?.needed, returnPath })}
                className="tap-target inline-flex w-fit items-center gap-1 text-sm font-medium text-spot-text hover:underline"
              >
                {next.label}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

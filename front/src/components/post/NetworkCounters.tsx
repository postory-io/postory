"use client"

import { useIntl, type IntlShape } from "react-intl"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { cn } from "@/lib/utils"
import { useNetworks } from "@/contexts/NetworksContext"
import { accountCharHardLimit, accountPostLength, accountPublishCharLimit, platformDisplayName } from "@/components/post/sessionPostLimits"
import { GradientAiIcon } from "@/components/ui/gradient-ai-icon"
import type { ConnectorResponse } from "@/types/connector"
import { Hint } from "@/components/ui/tooltip"
import { accountLabel } from "@/lib/platformNames"

export interface NetworkCounterItem {
  connector: ConnectorResponse
  /** The text this account gets: one entry, or a thread's parts. */
  parts: string[]
}

/** One account's count: its longest part, measured the way its network counts. */
export function counterState({ connector, parts }: NetworkCounterItem) {
  const count = Math.max(0, ...parts.map((text) => accountPostLength(connector, text)))
  // The account's own ceilings (`text_limits`): written for, and refused past.
  const soft = accountCharHardLimit(connector)
  const limit = accountPublishCharLimit(connector)
  const tone = count > limit ? "over" : count > soft ? "long" : "ok"
  return { count, soft, limit, tone } as const
}

/**
 * The amber "long" counter's tooltip on X: past what the account is written
 * for (its `text_limits.limit`, 280 while its tier is unread) yet under what
 * X accepts — only true with Premium.
 */
export function xLongHint(intl: Pick<IntlShape, "formatMessage">, limit: number): string {
  return intl.formatMessage(
    { id: "composer.counters.x_long_hint", defaultMessage: "Over {limit, number}: X takes it only if this account has Premium" },
    { limit },
  )
}

/** What a free X account takes. */
const X_FREE_LIMIT = 280

/** An X account whose tier isn't read yet: written for 280, though Premium would take more. */
function xTierUnknown(connector: ConnectorResponse, soft: number, limit: number): boolean {
  return connector.platform === "x" && Number.isFinite(limit) && soft < limit
}

/**
 * The counters under the composer editor: one per channel the post goes to,
 * all at once — `count / limit` against what that account is written for (a
 * free X account 280, X Premium 25,000 only once the tier is known, Threads
 * 500, Bluesky 300), red past what it refuses. A click picks that channel's
 * tab (`onSelect`).
 */
export function NetworkCounters({
  items,
  className,
  onSelect,
  onShorten,
}: {
  items: NetworkCounterItem[]
  className?: string
  onSelect?: (connectionId: string) => void
  /** A counter past its limit offers "Shorten for X with AI": one click runs it. */
  onShorten?: (connectionId: string) => void
}) {
  const intl = useIntl()
  // The limits are the network registry's: re-render when it arrives.
  useNetworks()
  if (items.length === 0) return null
  return (
    <ul
      aria-label={intl.formatMessage({ id: "composer.counters.label", defaultMessage: "Characters per channel" })}
      className={cn("flex flex-wrap items-center justify-end gap-1", className)}
    >
      {items.map((item) => {
        const { count, soft, limit, tone } = counterState(item)
        const known = Number.isFinite(soft)
        const handle = accountLabel(item.connector)
        const tierUnknown = xTierUnknown(item.connector, soft, limit)
        // Premium is read off the account (its verified tier): the chip says
        // why its limit is not 280 ("10 / 25,000" read as a bug).
        const xPremium = item.connector.platform === "x" && known && !tierUnknown && soft > X_FREE_LIMIT
        const label = known
          ? intl.formatMessage(
            { id: "composer.counters.account_of_limit", defaultMessage: "{handle}: {count, number} of {limit, number} characters" },
            { handle, count, limit: soft },
          )
          : intl.formatMessage(
            { id: "composer.counters.account_count", defaultMessage: "{handle}: {count, number} characters" },
            { handle, count },
          )
        const title = tone === "long" && item.connector.platform === "x"
          ? xLongHint(intl, soft)
          : tierUnknown
            ? intl.formatMessage({ id: "composer.counters.x_premium_note", defaultMessage: "Longer needs X Premium" })
            : xPremium
              ? intl.formatMessage({ id: "composer.counters.x_premium_known", defaultMessage: "X Premium: up to {limit, number} characters" }, { limit: soft })
              : item.connector.contentWarningChars
                ? intl.formatMessage(
                  { id: "composer.counters.content_warning", defaultMessage: "The content warning takes {count, plural, one {# character} other {# characters}} of the limit" },
                  { count: item.connector.contentWarningChars },
                )
                : undefined
        const Chip = onSelect ? "button" : "span"
        return (
          <li key={item.connector.id} className="contents">
          <Hint content={title}>
            <Chip
              {...(onSelect ? { type: "button" as const, onClick: () => onSelect(item.connector.id) } : {})}
              data-testid="network-counter"
              data-platform={item.connector.platform}
              aria-label={label}
              className={cn(
                "inline-flex h-6 items-center gap-1 rounded-full border border-border/60 bg-card pl-0.5 pr-2 text-xs tabular-nums",
                onSelect && "cursor-pointer transition-colors hover:bg-muted",
                tone === "over" ? "border-block-text/40 text-block-text font-medium" : tone === "long" ? "text-wait-text" : "text-muted-foreground",
              )}
            >
              <PlatformAvatar
                platform={item.connector.platform}
                avatarUrl={item.connector.platform_avatar_url}
                username={item.connector.platform_username}
                displayName={item.connector.platform_display_name}
                size={18}
                badgeSize={18}
              />
              <span aria-hidden="true" data-testid="network-counter-value" className="ltr-run">
                {known
                  ? `${intl.formatNumber(count)} / ${intl.formatNumber(soft)}`
                  : intl.formatNumber(count)}
              </span>
              {xPremium && (
                <span aria-hidden="true" data-testid="network-counter-premium">
                  · {intl.formatMessage({ id: "composer.counters.premium", defaultMessage: "Premium" })}
                </span>
              )}
              {tone === "long" && tierUnknown && (
                <span aria-hidden="true" className="hidden sm:inline">
                  · {intl.formatMessage({ id: "composer.counters.x_premium_note_short", defaultMessage: "needs Premium" })}
                </span>
              )}
            </Chip>
          </Hint>
          {onShorten && tone !== "ok" && known && (
            <button
              type="button"
              data-testid="network-counter-shorten"
              data-platform={item.connector.platform}
              onClick={() => onShorten(item.connector.id)}
              className={cn(
                "tap-target inline-flex h-6 cursor-pointer items-center gap-1 rounded-full border px-2 text-xs font-medium transition-colors hover:bg-muted",
                tone === "over" ? "border-block-text/40 text-block-text" : "border-wait-text/40 text-wait-text",
              )}
            >
              <GradientAiIcon className="size-3.5" />
              {intl.formatMessage(
                { id: "composer.counters.shorten_with_ai", defaultMessage: "Shorten for {network} with AI" },
                { network: platformDisplayName(item.connector.platform) },
              )}
            </button>
          )}
          </li>
        )
      })}
    </ul>
  )
}

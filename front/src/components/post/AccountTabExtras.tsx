"use client"

import { Clock } from "lucide-react"
import { useIntl } from "react-intl"
import { useFormatDelay } from "./useFormatDelay"
import { Hint } from "@/components/ui/tooltip"
import { PartCard, PartConnector } from "@/components/post/PartCard"
import { CommentCardLabel } from "@/components/post/FirstCommentField"

/**
 * An account's own tab shows what the Original sets for it, read only: the
 * wait before a part and the first comment it sends. They are edited in the
 * Original (the tooltip and the hint say so).
 */
export function RailReadOnlyWait({ seconds }: { seconds: number }) {
  const { formatMessage } = useIntl()
  const formatDelay = useFormatDelay()
  return (
    <Hint content={formatMessage({ id: "composer.account_tab.wait_hint", defaultMessage: "Waits are set under All channels" })}>
      <span
        data-testid="part-delay-readonly"
        tabIndex={0}
        aria-label={formatMessage({ id: "composer.delay.set", defaultMessage: "Wait {delay}" }, { delay: formatDelay(seconds) })}
        className="inline-flex min-h-8 min-w-8 flex-col items-center justify-center gap-0.5 rounded-lg bg-muted px-1 py-1 text-muted-foreground outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 @max-[30rem]/part:flex-row @max-[30rem]/part:gap-1"
      >
        <Clock className="size-4" aria-hidden="true" />
        <span className="text-[11px] font-medium leading-none tabular-nums" aria-hidden="true">{formatDelay(seconds, true)}</span>
      </span>
    </Hint>
  )
}

/** The post's first comment on an account's tab: its card, read only. */
export function ReadOnlyFirstComment({ text, delaySeconds }: { text: string; delaySeconds: number | null }) {
  const { formatMessage } = useIntl()
  if (!text.trim()) return null
  return (
    <div className="relative mt-3 pl-6" data-testid="first-comment-readonly">
      <PartConnector last />
      <PartCard
        header={<CommentCardLabel />}
        tools={(
          <span className="px-1.5 text-xs text-muted-foreground">
            {formatMessage({ id: "composer.account_tab.comment_hint", defaultMessage: "Edit the first comment under All channels." })}
          </span>
        )}
        rail={delaySeconds ? <RailReadOnlyWait seconds={delaySeconds} /> : undefined}
      >
        <p className="whitespace-pre-wrap break-words text-md leading-relaxed text-foreground/80">{text}</p>
      </PartCard>
    </div>
  )
}

"use client"

import type { ReactNode } from "react"
import { useIntl } from "react-intl"
import { TimeAgo } from "@/components/ui/time-ago"
import { cn } from "@/lib/utils"
import { postLength } from "@/lib/postLength"
import { postCharHardLimit } from "@/types/post"

/** A limit worth showing beside the count (Threads 500, Bluesky 300, LinkedIn
 *  3,000, a free X account's 280); X Premium's 25,000 shows only the count. */
const SHOWN_LIMIT_MAX = 3000

interface ContentCardFooterProps {
  content: string
  /** The platform the copy goes to, when one: the count is that platform's. */
  platform?: string | null
  /** The target account's own limit (a free X account: 280); else the platform's. */
  charLimit?: number
  isThread: boolean
  threadTotalChars: number
  createdAt?: string
  /** A word before the date ("Created"), where another date sits near it. */
  createdLabel?: string
  /** The post card's quick buttons. */
  quickBar?: ReactNode
  trailingFooterActions?: ReactNode
}

export function ContentCardFooter({
  content, platform, charLimit, isThread, threadTotalChars, createdAt, createdLabel,
  quickBar, trailingFooterActions,
}: ContentCardFooterProps) {
  const { formatMessage } = useIntl()
  return (
    <div className="flex flex-wrap items-center justify-between gap-y-1 pt-1">
      {/* grow: a trailing action with ml-auto (the Studio card's Queue ▾) sits at the right edge. */}
      <div className="flex min-w-0 max-w-full grow flex-wrap items-center gap-1">
        {quickBar}

        {trailingFooterActions}
      </div>
      {/* ml-auto keeps the meta right-aligned once the icon row wraps. Mono, as
          data: `271/500` where the platform has a short limit, else the count. */}
      <span className="ml-auto whitespace-nowrap text-[11px] tabular-nums text-faint">
        {(() => {
          const count = isThread ? threadTotalChars : postLength(platform, content)
          const limit = charLimit ?? postCharHardLimit(platform)
          if (isThread || limit > SHOWN_LIMIT_MAX) {
            return formatMessage(
              { id: "post_card.symbols", defaultMessage: "{count, plural, one {# character} other {# characters}}" },
              { count },
            )
          }
          return (
            <span className={cn(count > limit && "text-block-text")}>
              {formatMessage({ id: "post_card.count_of_limit", defaultMessage: "{count}/{limit}" }, { count, limit })}
            </span>
          )
        })()}{createdAt && <>{" · "}{createdLabel && <>{createdLabel} </>}<TimeAgo date={createdAt} className="cursor-default" /></>}
      </span>
    </div>
  )
}

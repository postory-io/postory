"use client"

import { useState, type MouseEvent, type ReactNode } from "react"
import { Check, Copy } from "lucide-react"
import { LuGhost } from "@/components/ui/reactIconsSubset"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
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
  isProcessing: boolean
  footerActions?: ReactNode
  /** The post card's quick buttons: in place of `footerActions`, Copy and Ghost. */
  quickBar?: ReactNode
  trailingFooterActions?: ReactNode
  isGhost: boolean
  onGhostChange?: (value: boolean) => void
  ghostDisabledReason?: string | null
  /** The Copy button (default); the posts list's preview keeps it in its "⋯". */
  showCopy?: boolean
}

export function ContentCardFooter({
  content, platform, charLimit, isThread, threadTotalChars, createdAt, createdLabel, isProcessing, footerActions,
  quickBar, trailingFooterActions, isGhost, onGhostChange, ghostDisabledReason, showCopy = true,
}: ContentCardFooterProps) {
  const { formatMessage } = useIntl()
  const [copied, setCopied] = useState(false)
  const handleCopyClick = async (e: MouseEvent) => {
    e.stopPropagation()
    await navigator.clipboard.writeText(content)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-y-1 pt-1">
      {/* grow: a trailing action with ml-auto (the Studio card's Queue ▾) sits at the right edge. */}
      <div className="flex min-w-0 max-w-full grow flex-wrap items-center gap-1">
        {quickBar ?? footerActions}

        {showCopy && !quickBar && <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={copied
                ? formatMessage({ id: "post_studio.actions.copied", defaultMessage: "Copied!" })
                : formatMessage({ id: "post_studio.actions.copy", defaultMessage: "Copy text" })}
              // Copying reads the text shown: a running turn is no reason to block it.
              onClick={handleCopyClick}
              className="text-muted-foreground hover:text-foreground"
            >
              {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
            </Button>
          </TooltipTrigger>
          <TooltipContent>{copied
            ? formatMessage({ id: "post_studio.actions.copied", defaultMessage: "Copied!" })
            : formatMessage({ id: "post_studio.actions.copy", defaultMessage: "Copy text" })}</TooltipContent>
        </Tooltip>}

        {onGhostChange && !quickBar && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span>
                <Button
                  variant={isGhost ? "secondary" : "ghost"}
                  size="icon-sm"
                  aria-label={ghostDisabledReason || (isGhost
                    ? formatMessage({ id: "post_studio.actions.ghost_active", defaultMessage: "Ghost post — disappears after 24h" })
                    : formatMessage({ id: "post_studio.actions.make_ghost", defaultMessage: "Make this a ghost post" }))}
                  disabled={isProcessing || !!ghostDisabledReason}
                  onClick={(e) => {
                    e.stopPropagation()
                    onGhostChange(!isGhost)
                  }}
                  className={cn(
                    "text-muted-foreground hover:text-foreground",
                    isGhost && "text-foreground",
                  )}
                >
                  <LuGhost className="size-4" />
                </Button>
              </span>
            </TooltipTrigger>
            <TooltipContent>
              {ghostDisabledReason
                ? ghostDisabledReason
                : isGhost
                  ? formatMessage({ id: "post_studio.actions.ghost_active", defaultMessage: "Ghost post — disappears after 24h" })
                  : formatMessage({ id: "post_studio.actions.make_ghost", defaultMessage: "Make this a ghost post" })}
            </TooltipContent>
          </Tooltip>
        )}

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

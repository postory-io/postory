"use client"

import { useRef, useState } from "react"
import { useIntl } from "react-intl"
import { AlertTriangle, ChevronRight } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "@/lib/utils"
import type { ComposerIssue } from "@/components/post/composerIssues"

/**
 * "2 issues": every current problem, each a way to its cause — the composer's
 * footer and the chat card's Queue alike. A row's click goes to the fix; a
 * channel that needs a reconnect offers it, a link in X's main post its move.
 */
export function IssuesBadge({
  issues, onIssue, onReconnect, onMoveLink, testId = "composer", className,
}: {
  issues: Pick<ComposerIssue, "key" | "message" | "reconnect" | "action">[]
  onIssue: (key: string) => void
  /** A row's Reconnect: its key. */
  onReconnect: (key: string) => void
  /** An issue's one-click fix (`action: "move_link"`): its key. */
  onMoveLink?: (key: string) => void
  /** Prefix of the test ids: `{testId}-issues`, `{testId}-issue`. */
  testId?: string
  className?: string
}) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  // A row's click closes the list, and its fix takes the focus once the list is gone — never handed back
  // to the badge, never pulled back by the sheet the card sits in (at 1280 and below the
  // list stayed open over Add media and the focus stayed on the row).
  const toFix = useRef<string | null>(null)
  const goToFix = (key: string) => {
    toFix.current = key
    setOpen(false)
  }
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid={`${testId}-issues`}
          className={cn(
            "tap-target inline-flex h-9 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-block-text transition-colors hover:bg-block/10 cursor-pointer",
            className,
          )}
        >
          <AlertTriangle className="size-3.5" aria-hidden="true" />
          {intl.formatMessage(
            { id: "composer.issues.count", defaultMessage: "{count, plural, one {# issue} other {# issues}}" },
            { count: issues.length },
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        side="top"
        className="w-[min(24rem,calc(100vw-1.5rem))] p-1.5"
        data-testid={`${testId}-issues-list`}
        onCloseAutoFocus={(event) => {
          const key = toFix.current
          toFix.current = null
          if (key === null) return
          event.preventDefault()
          onIssue(key)
        }}
      >
        <p className="px-2 pt-1 pb-1.5 text-[11px] font-medium text-muted-foreground">
          {intl.formatMessage({ id: "composer.issues.title", defaultMessage: "Fix these to send the post" })}
        </p>
        <ul className="flex flex-col">
          {issues.map((issue) => (
            <li key={issue.key} className="flex items-center gap-1">
              <button
                type="button"
                data-testid={`${testId}-issue`}
                onClick={() => goToFix(issue.key)}
                className="flex min-w-0 flex-1 items-start gap-2 rounded-md px-2 py-1.5 text-left text-xs text-foreground pointer-coarse:min-h-11 pointer-coarse:py-3 hover:bg-muted cursor-pointer"
              >
                <AlertTriangle className="mt-px size-3.5 shrink-0 text-block-text" aria-hidden="true" />
                <span className="min-w-0 flex-1 break-words">{issue.message}</span>
                <ChevronRight className="mt-px size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              </button>
              {issue.reconnect && (
                <Button type="button" variant="outline" size="sm" className="h-7 shrink-0 px-2 text-xs" onClick={() => onReconnect(issue.key)}>
                  {intl.formatMessage({ id: "schedule_row.reconnect", defaultMessage: "Reconnect" })}
                </Button>
              )}
              {issue.action === "move_link" && onMoveLink && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  data-testid={`${testId}-issue-move-link`}
                  className="h-7 shrink-0 px-2 text-xs"
                  onClick={() => onMoveLink(issue.key)}
                >
                  {intl.formatMessage({ id: "composer.issues.move_link", defaultMessage: "Move link to a reply" })}
                </Button>
              )}
            </li>
          ))}
        </ul>
      </PopoverContent>
    </Popover>
  )
}

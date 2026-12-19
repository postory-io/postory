"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { Loader2 } from "lucide-react"

import { cn } from "@/lib/utils"
import type { PublishFailureGroup } from "@/services/publish-tasks"
import { publishFailureMessage } from "./publishFailureMessage"
import { dropPostFailureGroup } from "./PostFailureGroupSource"
import { Hint } from "@/components/ui/tooltip"
import { accountLabel } from "@/lib/platformNames"

interface PostFailureGroupChipsProps {
  group: PublishFailureGroup
  onRetry?: (group: PublishFailureGroup) => void | Promise<void>
  /** Clear the misses for good, as the failures dialog's Dismiss (by post). */
  onDismiss?: (postId: string) => void | Promise<void>
  className?: string
}

/**
 * A direct publish that reached some accounts and not others archives the post
 * as if it were done. This strip keeps the misses on the card: one chip per
 * account that never got the post, with the retry that used to live only in the
 * global failures button.
 */
export function PostFailureGroupChips({ group, onRetry, onDismiss, className }: PostFailureGroupChipsProps) {
  const { formatMessage } = useIntl()
  const [isRetrying, setIsRetrying] = useState(false)
  const failed = group.tasks.filter((task) => task.status === "failed")
  if (failed.length === 0) return null

  const retry = async () => {
    if (!onRetry || isRetrying) return
    setIsRetrying(true)
    try {
      await onRetry(group)
    } finally {
      setIsRetrying(false)
    }
  }

  return (
    <div
      className={cn(
        "rounded-b-xl border border-t-0 border-border bg-muted/30 px-3 py-2.5 -mt-[1px]",
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        {failed.map((task) => (
          <Hint key={task.task_id} content={publishFailureMessage(task, formatMessage)}>
            <span className="inline-flex items-center gap-1 bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
              {formatMessage(
                { id: "publish_failures.chip_missed", defaultMessage: "Didn’t reach {account}" },
                { account: accountLabel(task) },
              )}
            </span>
          </Hint>
        ))}
        {onRetry && (
          <button
            type="button"
            onClick={retry}
            disabled={isRetrying}
            className="inline-flex items-center gap-1 rounded-lg border border-border bg-background px-2 py-0.5 text-[11px] text-foreground transition-colors hover:bg-muted disabled:opacity-50"
          >
            {isRetrying && <Loader2 className="size-3 animate-spin" />}
            {formatMessage({ id: "publish_failures.chip_retry", defaultMessage: "Retry" })}
          </button>
        )}
        {onDismiss && (
          <button
            type="button"
            data-testid="post-failure-dismiss"
            onClick={() => { dropPostFailureGroup(group.post_id); void onDismiss(group.post_id) }}
            disabled={isRetrying}
            className="inline-flex items-center gap-1 rounded-lg border border-border bg-background px-2 py-0.5 text-[11px] text-foreground transition-colors hover:bg-muted disabled:opacity-50"
          >
            {formatMessage({ id: "publish_failures.dismiss", defaultMessage: "Dismiss" })}
          </button>
        )}
      </div>
    </div>
  )
}

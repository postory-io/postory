"use client"

import Link from "next/link"
import { useIntl } from "react-intl"
import { CheckCircle2, ExternalLink, Loader2, RotateCcw, Unplug, XCircle } from "lucide-react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { PlatformBadge } from "@/components/ui/platform-badge"
import type { PublishTaskStatus } from "@/services/publish-tasks"
import { platformLabel, accountLabel } from "@/lib/platformNames"
import { reconnectChannel } from "@/components/connectors/reconnect"
import { needsReconnect, publishFailureMessage } from "./publishFailureMessage"
import { OpenFailedPostButton } from "./PublishFailuresDialog"

interface PublishBatchResultsDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  results: PublishTaskStatus[]
  onRetryFailed: () => void
}

/** The network standing alone: "X/Twitter", "LinkedIn Personal", … */
const label = (platform: string): string => platformLabel(platform)

export function PublishBatchResultsDialog({
  open,
  onOpenChange,
  results,
  onRetryFailed,
}: PublishBatchResultsDialogProps) {
  const { formatMessage } = useIntl()
  const failed = results.filter((result) => result.status === "failed")
  const authFailures = failed.filter(needsReconnect)
  const completed = results.filter((result) => result.status === "completed")
  const processing = results.filter((result) => result.status === "processing")
  // One batch is one post: its failed rows name it and where it lives now.
  const failedPost = failed.find((result) => !!result.post_id)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={cn("max-h-[85dvh] overflow-y-auto sm:max-w-lg", failedPost?.post_id && "sm:max-w-[40rem]")}>
        <DialogHeader>
          <DialogTitle>{formatMessage({ id: "publish_results.title", defaultMessage: "Publishing results" })}</DialogTitle>
          <DialogDescription aria-live="polite">
            {processing.length > 0
              ? formatMessage(
                { id: "publish_results.progress", defaultMessage: "{completed} of {total} channels published." },
                { completed: completed.length, total: results.length },
              )
              : failed.length > 0
                ? formatMessage(
                  { id: "publish_results.partial", defaultMessage: "{completed} published, {failed} failed." },
                  { completed: completed.length, failed: failed.length },
                )
                : formatMessage(
                  { id: "publish_results.all_published", defaultMessage: "Published to all {count} channels." },
                  { count: completed.length },
                )}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-2 py-2">
          {results.map((result) => {
            return (
              <div
                key={result.task_id}
                data-testid="publish-result-row"
                data-status={result.status}
                data-platform={result.platform}
                className="flex items-center gap-3 rounded-lg border border-border bg-muted/20 p-3"
              >
                <PlatformBadge platform={result.platform} size={18} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">
                    {result.platform_username
                      ? accountLabel(result)
                      : label(result.platform)}
                  </p>
                  {result.status === "failed" && (
                    <p className="mt-0.5 text-xs text-block-text">
                      {publishFailureMessage(result, formatMessage)
                        ?? formatMessage({ id: "publish_failures.publishing_failed", defaultMessage: "Publishing failed" })}
                    </p>
                  )}
                </div>
                {result.status === "processing" ? (
                  <span className="shrink-0">
                    <span className="sr-only">{formatMessage({ id: "publish_results.status_publishing", defaultMessage: "Publishing" })}</span>
                    <Loader2 className="size-4 animate-spin text-muted-foreground" aria-hidden="true" />
                  </span>
                ) : result.status === "completed" ? (
                  <span className="shrink-0">
                    <span className="sr-only">{formatMessage({ id: "publish_results.status_published", defaultMessage: "Published" })}</span>
                    <CheckCircle2 className="size-4 text-run-text" aria-hidden="true" />
                  </span>
                ) : (
                  <span className="shrink-0">
                    <span className="sr-only">{formatMessage({ id: "publish_results.status_failed", defaultMessage: "Failed" })}</span>
                    <XCircle className="size-4 text-block-text" aria-hidden="true" />
                  </span>
                )}
                {result.permalink && (
                  <Button variant="ghost" size="icon-sm" asChild>
                    <a
                      href={result.permalink}
                      target="_blank"
                      rel="noreferrer"
                      aria-label={formatMessage(
                        { id: "publish_results.view_post_for", defaultMessage: "View post for {account}" },
                        { account: result.platform_username ? accountLabel(result) : label(result.platform) },
                      )}
                    >
                      <ExternalLink className="size-4" aria-hidden="true" />
                    </a>
                  </Button>
                )}
              </div>
            )
          })}
        </div>

        <DialogFooter className="sm:flex-wrap">
          <Button variant="outline" onClick={() => onOpenChange(false)}>{formatMessage({ id: "common.close", defaultMessage: "Close" })}</Button>
          {authFailures.length === 1 && (
            // One channel: its own flow, over the page (`reconnectChannel`).
            <Button
              variant="outline"
              onClick={() => {
                onOpenChange(false)
                reconnectChannel({ platform: authFailures[0].platform, connectionId: authFailures[0].connection_id }, "publish_results")
              }}
            >
              <Unplug className="size-4" />
              {formatMessage({ id: "schedule_row.reconnect", defaultMessage: "Reconnect" })}
            </Button>
          )}
          {authFailures.length > 1 && (
            <Button variant="outline" asChild>
              <Link href="/settings/channels" onClick={() => onOpenChange(false)}>
                <Unplug className="size-4" />
                {formatMessage({ id: "publish_results.reconnect_accounts", defaultMessage: "Reconnect channels" })}
              </Link>
            </Button>
          )}
          {failedPost?.post_id && (
            <OpenFailedPostButton
              postId={failedPost.post_id}
              postStatus={failedPost.post_status}
              onOpenChange={onOpenChange}
              size="default"
              variant="outline"
            />
          )}
          {failed.length > 0 && (
            <Button onClick={onRetryFailed}>
              <RotateCcw className="size-4" />
              {formatMessage({ id: "publish_results.retry_failed", defaultMessage: "Retry failed" })}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

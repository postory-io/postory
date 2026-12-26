"use client"

import Link from "next/link"
import { useIntl } from "react-intl"
import { ExternalLink, RotateCcw, Unplug, XCircle } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { PlatformBadge } from "@/components/ui/platform-badge"
import { reconnectChannel } from "@/components/connectors/reconnect"
import { platformLabel, accountLabel } from "@/lib/platformNames"
import { POSTS_LIST_PATHNAME, postsListPostUrl, type PostsListStatus } from "@/lib/postsListUrl"
import type { PublishFailureGroup } from "@/services/publish-tasks"
import { needsReconnect, publishFailureMessage } from "./publishFailureMessage"

interface PublishFailuresDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  groups: PublishFailureGroup[]
  retryingPostId: string | null
  onRetry: (group: PublishFailureGroup) => void
  onDismiss: (group: PublishFailureGroup) => void
  onDismissAll: () => void
}



/**
 * The list tab a failed publish's post opens on: Failed, which lists a failed
 * Publish now whatever its post's status.
 */
function failureTab(postStatus: string): PostsListStatus | undefined {
  return ["draft", "scheduled", "archived"].includes(postStatus) ? "failed" : undefined
}

/**
 * "Open post": the posts list on a failed publish's post, to edit it there.
 * Nothing for a post no list shows (a Studio chat's hidden post, a deleted one).
 * On the list page itself a native pushState (the page reads its params), the
 * dialog closing either way.
 */
export function OpenFailedPostButton({ postId, postStatus, onOpenChange, size = "xs", variant = "ghost" }: {
  postId: string
  postStatus: string | null | undefined
  onOpenChange: (open: boolean) => void
  size?: "xs" | "default"
  variant?: "ghost" | "outline"
}) {
  const { formatMessage } = useIntl()
  if (!postStatus || !["draft", "scheduled", "archived"].includes(postStatus)) return null
  const href = postsListPostUrl(postId, failureTab(postStatus))
  return (
    <Button variant={variant} size={size} asChild>
      <Link
        href={href}
        data-testid="publish-open-post"
        onClick={(event) => {
          if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
          onOpenChange(false)
          if (window.location.pathname !== POSTS_LIST_PATHNAME) return
          event.preventDefault()
          window.history.pushState(null, "", href)
        }}
      >
        {formatMessage({ id: "publish_failures.open_post", defaultMessage: "Open post" })}
        <ExternalLink className={size === "xs" ? "size-3" : "size-4"} />
      </Link>
    </Button>
  )
}

export function PublishFailuresDialog({
  open,
  onOpenChange,
  groups,
  retryingPostId,
  onRetry,
  onDismiss,
  onDismissAll,
}: PublishFailuresDialogProps) {
  const { formatMessage } = useIntl()
  const failureCount = groups.reduce((total, group) => total + group.tasks.length, 0)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85dvh] overflow-y-auto sm:max-w-xl grid-cols-1">
        <DialogHeader className="pr-6">
          <DialogTitle>{formatMessage({ id: "publish_failures.title", defaultMessage: "Publishes that need attention" })}</DialogTitle>
          <DialogDescription>
            {formatMessage(
              {
                id: "publish_failures.description",
                defaultMessage: "{count, plural, one {# channel did} other {# channels did}} not publish. Successful channels will not be posted again. These stay here until a retry succeeds or you dismiss them.",
              },
              { count: failureCount },
            )}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-2">
          {groups.map((group) => (
            <section key={group.post_id} className="rounded-xl border border-border bg-muted/10 p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <h3 className="text-sm font-medium">
                  {formatMessage(
                    { id: "publish_failures.group_count", defaultMessage: "{count, plural, one {# failed channel} other {# failed channels}}" },
                    { count: group.tasks.length },
                  )}
                </h3>
                <OpenFailedPostButton postId={group.post_id} postStatus={group.post_status} onOpenChange={onOpenChange} />
              </div>

              <div className="space-y-2">
                {group.tasks.map((task) => {
                  const reconnect = needsReconnect(task)
                  return (
                    <div
                      key={task.task_id}
                      data-testid="publish-failure-row"
                      data-platform={task.platform}
                      data-username={task.platform_username ?? ""}
                      // A phone puts Reconnect under the handle rather than truncating it.
                      className={`flex items-center gap-x-3 gap-y-2 rounded-lg border border-border bg-background p-3${reconnect ? " flex-wrap" : ""}`}
                    >
                      <PlatformBadge platform={task.platform} size={18} />
                      <div className="min-w-0 flex-1 basis-48">
                        <p className="ltr-run truncate text-sm font-medium">
                          {task.platform_username
                            ? accountLabel(task)
                            : platformLabel(task.platform)}
                        </p>
                        <p className="mt-0.5 text-xs text-block-text">
                          {publishFailureMessage(task, formatMessage)
                            ?? formatMessage({ id: "publish_failures.publishing_failed", defaultMessage: "Publishing failed" })}
                        </p>
                      </div>
                      {reconnect ? (
                        // Straight into this row's channel, over the page (`reconnectChannel`).
                        <Button
                          variant="outline"
                          size="sm"
                          className="ml-auto shrink-0"
                          data-testid="publish-failure-reconnect"
                          onClick={() => {
                            onOpenChange(false)
                            reconnectChannel({ platform: task.platform, connectionId: task.connection_id }, "publish_failures")
                          }}
                        >
                          <Unplug className="size-3.5" />
                          {formatMessage({ id: "schedule_row.reconnect", defaultMessage: "Reconnect" })}
                        </Button>
                      ) : (
                        <XCircle className="size-4 shrink-0 text-block-text" aria-hidden="true" />
                      )}
                    </div>
                  )
                })}
              </div>

              <div className="mt-3 flex flex-wrap justify-end gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  data-testid="publish-failure-dismiss"
                  onClick={() => onDismiss(group)}
                  disabled={retryingPostId !== null}
                >
                  {formatMessage({ id: "publish_failures.dismiss", defaultMessage: "Dismiss" })}
                </Button>
                <Button
                  size="sm"
                  onClick={() => onRetry(group)}
                  disabled={retryingPostId !== null}
                  aria-busy={retryingPostId === group.post_id || undefined}
                >
                  <RotateCcw
                    className={retryingPostId === group.post_id ? "animate-spin" : ""}
                    aria-hidden="true"
                  />
                  {formatMessage(
                    { id: "publish_failures.retry_group", defaultMessage: "{count, plural, one {Retry failed channel} other {Retry failed channels}}" },
                    { count: group.tasks.length },
                  )}
                </Button>
              </div>
            </section>
          ))}
        </div>

        <DialogFooter>
          {groups.length > 1 && (
            <Button
              variant="ghost"
              data-testid="publish-failures-dismiss-all"
              onClick={onDismissAll}
              disabled={retryingPostId !== null}
            >
              {formatMessage({ id: "publish_failures.dismiss_all", defaultMessage: "Dismiss all" })}
            </Button>
          )}
          <Button variant="outline" onClick={() => onOpenChange(false)}>{formatMessage({ id: "common.close", defaultMessage: "Close" })}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

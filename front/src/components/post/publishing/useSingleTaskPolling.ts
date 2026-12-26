"use client";

import { useEffect } from "react";
import type { IntlShape } from "react-intl";
import { toast } from "sonner";
import analytics from "@/lib/analytics";
import { getPublishTasksStatus } from "@/services/publish-tasks";
import { notifyCreditsSpent } from "@/services/usage";
import { ApiError } from "@/services/api";
import { platformName } from "@/lib/platformNames";
import { reconnectChannel } from "@/components/connectors/reconnect";
import { deliveryNoteMessage, publishFailureMessage } from "@/components/post/publishFailureMessage";
import { PUBLISH_BATCH_FINISHED_EVENT, type PublishTaskContextType } from "./publishingContext";
import type { PublishingState } from "./usePublishingState";
import { POLL_INTERVAL, POLL_FAILURES_BEFORE_REPORT, isExpectedPollFailure } from "./pollingPolicy";
import { longWait, threadWaitingMessage, toastLongWait, waitingTasks, waitMark } from "./threadWait";

export function useSingleTaskPolling(
  { activeTasks, activeTasksRef, setActiveTasks, userId, captureOwner, isCurrentOwner }: PublishingState,
  dispatchPublish: PublishTaskContextType["dispatchPublish"],
  intl: IntlShape,
) {
  useEffect(() => {
    if (activeTasks.length === 0) return;

    let consecutiveFailures = 0;
    // How each waiting thread stood when last read: a part gone out since reloads its cards.
    const waitMarks = new Map<string, string>();
    const owner = captureOwner();
    let cancelled = false;
    let polling = false;

    const interval = setInterval(async () => {
      if (cancelled || polling) return;
      polling = true;
      const trackingIds = activeTasksRef.current.map((a) => a.taskId);
      try {
        const response = await getPublishTasksStatus(trackingIds);
        if (cancelled) return;
        const completedOrFailed = response.tasks.filter(
          (t) => t.status === "completed" || t.status === "failed"
        );
        // A thread part-way out says once when its next part goes and lets the toast close; an
        // upload the network takes over several runs keeps it, saying its stage (D01).
        for (const task of waitingTasks(response.tasks)) {
          const active = activeTasksRef.current.find((a) => a.taskId === task.task_id);
          if (!active) continue;
          if (longWait([task])) {
            if (!active.quiet) {
              toastLongWait(intl, task, active.toastId);
              setActiveTasks((prev) => prev.map((a) => (a.taskId === task.task_id ? { ...a, quiet: true } : a)));
            }
            const mark = waitMark([task]);
            if (waitMarks.get(task.task_id) !== mark) {
              waitMarks.set(task.task_id, mark);
              window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId: active.postId } }));
            }
          } else if (!active.quiet) toast.loading(threadWaitingMessage(intl, task), { id: active.toastId, duration: Infinity });
        }
        // The delivery is charged when it is out: read the balance again (D04).
        if (completedOrFailed.some((t) => t.status === "completed"
          && activeTasksRef.current.some((a) => a.taskId === t.task_id))) notifyCreditsSpent();

        for (const task of completedOrFailed) {
          const active = activeTasksRef.current.find((a) => a.taskId === task.task_id);
          if (!active) continue;

          const platformLabel = platformName(task.platform, "Threads");

          if (task.status === "completed") {
            // post_published is fired server-side from the Celery publisher
            // task so the event is reliable even when the tab is closed mid-publish.
            active.onSuccess?.();
            if (!active.quiet) toast.success(
              intl.formatMessage(
                { id: "publish.toast.posted_to", defaultMessage: "Posted to {platform}!" },
                { platform: platformLabel },
              ),
              {
              id: active.toastId,
              duration: 60000,
              closeButton: true,
              // Out, but YouTube refused its cover: the owner can fix it in YouTube Studio.
              description: deliveryNoteMessage(task.delivery_note, intl.formatMessage) ?? undefined,
              action: task.permalink
                ? {
                    label: intl.formatMessage({ id: "publish.toast.view", defaultMessage: "View" }),
                    onClick: () => window.open(task.permalink!, "_blank", "noopener,noreferrer"),
                  }
                : undefined,
              },
            );
          } else if (task.failure_code === "cancelled") {
            // Its user cancelled it before its upload: said where it was cancelled, no failure to retry.
            toast.dismiss(active.toastId);
          } else if (task.status === "failed") {
            if (task.is_auth_error) {
              toast.error(
                intl.formatMessage(
                  {
                    id: "publish.toast.failed_reconnect",
                    defaultMessage: "Failed — reconnect your {platform} channel",
                  },
                  { platform: platformLabel },
                ),
                {
                id: active.toastId,
                duration: Infinity,
                closeButton: true,
                action: {
                  label: intl.formatMessage({ id: "publish.toast.reconnect", defaultMessage: "Reconnect" }),
                  onClick: () => reconnectChannel({ platform: task.platform, connectionId: task.connection_id }, "publish_toast"),
                },
                },
              );
            } else {
              toast.error(
                publishFailureMessage(task, intl.formatMessage) ??
                  intl.formatMessage(
                    { id: "publish.toast.failed_to_post", defaultMessage: "Failed to post to {platform}" },
                    { platform: platformLabel },
                  ),
                {
                id: active.toastId,
                duration: Infinity,
                closeButton: true,
                action: {
                  label: intl.formatMessage({ id: "publish.toast.retry", defaultMessage: "Retry" }),
                  onClick: () => {
                    if (!isCurrentOwner(owner)) return;
                    dispatchPublish(
                      active.postId,
                      active.connectionId,
                      active.text,
                      active.platform,
                      active.topicTag,
                      active.communityId,
                      active.shareWithFollowers,
                      active.onSuccess,
                      active.source,
                      undefined,
                      active.isGhost,
                    );
                  },
                },
                },
              );
            }
          }

          setActiveTasks((prev) => prev.filter((a) => a.taskId !== task.task_id));
          // Done or failed, the post left "Publishing": its lists read it again.
          window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId: active.postId } }));
        }
        // Reset only once the whole tick succeeded: this try also wraps the toast
        // loop above, so a client-side throw in there stays counted.
        consecutiveFailures = 0;
      } catch (err) {
        if (cancelled) return;
        // Polling error — will retry on next interval
        if (!isExpectedPollFailure(err)) {
          consecutiveFailures += 1;
          if (consecutiveFailures === POLL_FAILURES_BEFORE_REPORT) {
            analytics.capture("publish_status_polling_failed", {
              scope: "task",
              task_ids: trackingIds.length,
              http_status: err instanceof ApiError ? err.status : undefined,
              error_name: err instanceof Error ? err.name : undefined,
              error_message: (err instanceof Error ? err.message : String(err)).slice(0, 500),
            });
          }
        }
      } finally {
        polling = false;
      }
    }, POLL_INTERVAL);

    return () => { cancelled = true; clearInterval(interval); };
  }, [activeTasks.length, activeTasksRef, setActiveTasks, dispatchPublish, intl, userId, captureOwner, isCurrentOwner]);

}

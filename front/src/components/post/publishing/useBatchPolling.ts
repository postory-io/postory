"use client";

import { useEffect, type Dispatch, type SetStateAction } from "react";
import type { IntlShape } from "react-intl";
import { toast } from "sonner";
import analytics from "@/lib/analytics";
import { getPublishTasksStatus } from "@/services/publish-tasks";
import { notifyCreditsSpent } from "@/services/usage";
import { ApiError } from "@/services/api";
import { PUBLISH_BATCH_FINISHED_EVENT, type BatchResult } from "./publishingContext";
import type { PublishingState } from "./usePublishingState";
import { POLL_INTERVAL, POLL_FAILURES_BEFORE_REPORT, isExpectedPollFailure } from "./pollingPolicy";
import { longWait, nextWaitingPoll, partialThreadMessage, threadWaitingMessage, toastLongWait, waitingTasks, waitMark } from "./threadWait";

export function useBatchPolling(
  { activeBatches, activeBatchesRef, setActiveBatches, persistBatches, userId, captureOwner, isCurrentOwner }: PublishingState,
  intl: IntlShape,
  refreshFailures: () => Promise<void>,
  setBatchResult: Dispatch<SetStateAction<BatchResult | null>>,
  setResultsOpen: Dispatch<SetStateAction<boolean>>,
) {
  useEffect(() => {
    if (activeBatches.length === 0) return;

    // Per-batch failure streaks — one stuck batch must not mask another.
    const failuresByBatch = new Map<string, number>();
    // A thread waiting on its next part is read at that part, not every tick (D01).
    const quietUntil = new Map<string, number>();
    // How each waiting batch stood when last read: a part gone out since reloads its cards.
    const waitMarks = new Map<string, string>();
    const owner = captureOwner();
    let cancelled = false;
    let polling = false;

    const poll = async () => {
      if (cancelled || polling) return;
      polling = true;
      try {
      for (const batch of activeBatchesRef.current) {
        if (cancelled) return;
        if ((quietUntil.get(batch.batchId) ?? 0) > Date.now()) continue;
        quietUntil.delete(batch.batchId);
        let failure: unknown;
        try {
          const response = await getPublishTasksStatus(batch.taskIds, batch.batchId);
          if (cancelled) return;
          if (response.tasks.length === 0) {
            // No rows for a batch id we are tracking is terminal, not a blip:
            // the rows are written before /batch answers, so an empty result
            // means they are gone (or belong to someone else). Stop, or the
            // toast hangs on "Resuming publish..." forever.
            toast.dismiss(batch.toastId);
            setActiveBatches((previous) => {
              const next = previous.filter((entry) => entry.batchId !== batch.batchId);
              persistBatches(next);
              return next;
            });
            continue;
          }
          const completed = response.tasks.filter((task) => task.status === "completed");
          const ended = response.tasks.filter((task) => task.status === "failed");
          // One its user cancelled before its upload is no failure: said where it was cancelled.
          const failed = ended.filter((task) => task.failure_code !== "cancelled");
          const terminal = completed.length + ended.length;

          if (terminal < response.tasks.length) {
            // Part 1 is live and the next part waits for its delay: the batch
            // stays tracked (and survives a reload) until the whole thread is out.
            const held = longWait(response.tasks);
            if (held) {
              quietUntil.set(batch.batchId, nextWaitingPoll(held));
              const mark = waitMark(response.tasks);
              const moved = waitMarks.get(batch.batchId) !== mark;
              waitMarks.set(batch.batchId, mark);
              if (!batch.quiet) {
                toastLongWait(intl, held, batch.toastId);
                // What is out already is charged, what failed is asked about now, not hours later.
                if (completed.length > 0) notifyCreditsSpent();
                if (failed.length > 0) void refreshFailures();
                setActiveBatches((previous) => {
                  const next = previous.map((item) => (item.batchId === batch.batchId ? { ...item, quiet: true } : item));
                  persistBatches(next);
                  return next;
                });
              }
              if (moved) {
                window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId: batch.postId } }));
              }
              continue;
            }
            // Its next part is being sent: still no toast, the card shows it.
            if (batch.quiet) continue;
            const [waiting] = waitingTasks(response.tasks);
            if (waiting) {
              quietUntil.set(batch.batchId, nextWaitingPoll(waiting));
              toast.loading(threadWaitingMessage(intl, waiting), { id: batch.toastId, duration: Infinity });
              continue;
            }
            toast.loading(
              intl.formatMessage(
                {
                  id: "publish.toast.batch_progress",
                  defaultMessage: "{done} of {total} channels published...",
                },
                { done: completed.length, total: response.tasks.length },
              ),
              { id: batch.toastId, duration: Infinity },
            );
            continue;
          }

          if (completed.length > 0) {
            // Each delivery is charged when its last part is out: the balance
            // is read again once, at the batch's end (D04).
            notifyCreditsSpent();
            batch.onSuccess?.();
          }
          // Every finished batch, all-failed too: the post left "Publishing",
          // so the lists and the calendar read it again.
          window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, {
            detail: { postId: batch.postId },
          }));
          const finishedResult = { postId: batch.postId, results: response.tasks.filter((task) => task.failure_code !== "cancelled") };
          const openResults = () => {
            if (!isCurrentOwner(owner)) return;
            setBatchResult(finishedResult);
            setResultsOpen(true);
          };
          if (failed.length === 0 && completed.length === 0) {
            toast.dismiss(batch.toastId);
          } else if (failed.length === 0 && batch.quiet) {
            // The wait's toast closed long ago: the card and the chat say it is out.
          } else if (failed.length === 0) {
            toast.success(
              intl.formatMessage(
                {
                  id: "publish.toast.published_all",
                  defaultMessage:
                    "{count, plural, one {Published to # channel!} other {Published to all # channels!}}",
                },
                { count: completed.length },
              ),
              {
                id: batch.toastId,
                duration: 60000,
                closeButton: true,
                action: {
                  label: intl.formatMessage({ id: "publish.toast.view_results", defaultMessage: "View results" }),
                  onClick: openResults,
                },
              },
            );
          } else {
            toast.error(
              partialThreadMessage(intl, completed, failed) ?? intl.formatMessage(
                { id: "publish.toast.partial", defaultMessage: "{done} published, {failed} failed" },
                { done: completed.length, failed: failed.length },
              ),
              {
                id: batch.toastId,
                duration: Infinity,
                closeButton: true,
                action: {
                  label: intl.formatMessage({ id: "publish.toast.review", defaultMessage: "Review" }),
                  onClick: openResults,
                },
              },
            );
          }

          setActiveBatches((previous) => {
            const next = previous.filter((item) => item.batchId !== batch.batchId);
            persistBatches(next);
            return next;
          });
          void refreshFailures();
        } catch (err) {
          // A transient polling failure is retried on the next interval.
          failure = err;
        } finally {
          // In `finally`, not after the try/catch: the healthy in-progress path
          // `continue`s out of the block, and that is still a good tick.
          if (cancelled) {
            // An old account's response cannot notify or mutate the new one.
          } else if (failure === undefined) {
            failuresByBatch.delete(batch.batchId);
          } else if (!isExpectedPollFailure(failure)) {
            const failures = (failuresByBatch.get(batch.batchId) ?? 0) + 1;
            failuresByBatch.set(batch.batchId, failures);
            if (failures === POLL_FAILURES_BEFORE_REPORT) {
              analytics.capture("publish_status_polling_failed", {
                scope: "batch",
                task_ids: batch.taskIds.length,
                http_status: failure instanceof ApiError ? failure.status : undefined,
                error_name: failure instanceof Error ? failure.name : undefined,
                error_message: (
                  failure instanceof Error ? failure.message : String(failure)
                ).slice(0, 500),
              });
            }
          }
        }
      }
      } finally {
        polling = false;
      }
    };

    void poll();
    const interval = setInterval(poll, POLL_INTERVAL);
    return () => { cancelled = true; clearInterval(interval); };
  }, [activeBatches.length, activeBatchesRef, setActiveBatches, intl, persistBatches, refreshFailures, setBatchResult, setResultsOpen, userId, captureOwner, isCurrentOwner]);

}

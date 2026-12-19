"use client";

import { useState } from "react";
import { Loader2, RotateCcw } from "lucide-react";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import {
  dropPostFailureGroup,
  refreshPostFailureGroups,
  usePostFailureGroup,
} from "@/components/post/PostFailureGroupSource";
import { useRetryFailedRows } from "@/components/post/useRetryFailedRows";
import { usePublishTask } from "@/components/PublishTaskProvider";
import { listScheduledPosts } from "@/services/scheduled-posts";

/**
 * The Retry of a Studio card whose post failed (`placement.state` failed), its
 * one primary as the posts list card's. A failed Publish now
 * resumes the original publish from its last live part, as the composer's
 * failure strip and the "N failed publishes" dialog do — never a fresh Queue
 * that would post part 1 again; a failed scheduled delivery goes back in the
 * queue a minute out, as the list's Retry does. A thread that went out only in
 * part (`partial`) says "Retry the rest" and draws nothing with nothing to
 * resume (dismissed); a whole failure with nothing found opens the editor.
 */
export function PlacementRetry({ postId, partial = false, disabled, onRetried, onFallback }: {
  postId: string | null;
  partial?: boolean;
  disabled?: boolean;
  /** The retry was accepted: the board reads it again (it says Publishing or Scheduled). */
  onRetried?: () => void;
  /** Nothing to retry here (or a copy to review first): the post's editor. */
  onFallback?: () => void;
}) {
  const { formatMessage } = useIntl();
  const { dispatchBatch } = usePublishTask();
  const group = usePostFailureGroup(postId ?? "", !!postId);
  const retryRows = useRetryFailedRows();
  const [retrying, setRetrying] = useState(false);
  const resumable = (group?.tasks ?? []).filter(
    (task) => task.status === "failed" && !!task.connection_id && !!task.publish_task_id,
  );
  if (partial && (!group || resumable.length === 0)) return null;
  if (!postId) return null;

  const retry = async () => {
    if (retrying) return;
    setRetrying(true);
    try {
      if (group && resumable.length > 0) {
        const accepted = await dispatchBatch(
          group.post_id,
          resumable.map((task) => task.connection_id!),
          undefined,
          resumable.map((task) => task.publish_task_id!),
        );
        if (!accepted) return;
        dropPostFailureGroup(group.post_id);
        void refreshPostFailureGroups(true);
        onRetried?.();
        return;
      }
      const { scheduledPosts } = await listScheduledPosts({ postId });
      if (!scheduledPosts.some((row) => row.status === "failed")) {
        onFallback?.();
        return;
      }
      await retryRows(postId, scheduledPosts, { onChanged: () => onRetried?.(), onReview: () => onFallback?.() });
    } catch {
      onFallback?.();
    } finally {
      setRetrying(false);
    }
  };

  return (
    <Button
      variant="accent"
      size="sm"
      data-testid="placement-retry"
      className="pointer-coarse:h-11"
      disabled={disabled || retrying}
      onClick={() => void retry()}
    >
      {retrying ? <Loader2 className="size-3.5 animate-spin" /> : <RotateCcw className="size-3.5" />}
      {partial
        ? formatMessage({ id: "studio.work.retry_rest", defaultMessage: "Retry the rest" })
        : formatMessage({ id: "posts.card.retry", defaultMessage: "Retry" })}
    </Button>
  );
}

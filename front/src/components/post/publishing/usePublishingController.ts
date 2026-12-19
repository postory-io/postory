"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { createPublishBatch, createPublishTask, dismissPublishFailures,
  getPublishFailures, type PublishBatchResponse, type PublishFailureGroup } from "@/services/publish-tasks";
import { ApiError, isLimitError, isXReauthError } from "@/services/api";
import { apiErrorText, isDeliveryClaimConflict } from "@/lib/apiErrorText";
import { platformName } from "@/lib/platformNames";
import { PUBLISH_BATCH_FINISHED_EVENT, type ActiveBatch, type BatchResult, type PublishSource,
  type PublishTaskContextType } from "./publishingContext";
import { usePublishingState } from "./usePublishingState";
import { useSingleTaskPolling } from "./useSingleTaskPolling";
import { useBatchPolling } from "./useBatchPolling";

export function usePublishingController() {
  const intl = useIntl();
  const state = usePublishingState(intl);
  const { activeTasks, setActiveTasks, activeBatches, setActiveBatches,
    persistBatches, isAuthenticated, isAuthLoading, isVerified, userId,
    captureOwner, isCurrentOwner } = state;
  const [batchResult, setBatchResult] = useState<BatchResult | null>(null);
  const [resultsOpen, setResultsOpen] = useState(false);
  const [failureGroups, setFailureGroups] = useState<PublishFailureGroup[]>([]);
  const [failuresOpen, setFailuresOpen] = useState(false);
  const [retryingPostId, setRetryingPostId] = useState<string | null>(null);

  const refreshFailures = useCallback(async () => {
    const owner = captureOwner();
    try {
      const response = await getPublishFailures();
      if (!isCurrentOwner(owner)) return;
      setFailureGroups(response.groups);
      // An empty list leaves nothing to act on: "0 channels did not publish" is no dialog.
      if (response.groups.length === 0) setFailuresOpen(false);
    } catch {
      // Recovery is secondary to the active publishing flow. A future mount or
      // completed batch will retry this durable read.
    }
  }, [captureOwner, isCurrentOwner]);

  // Publish routes need a verified email; an unverified user would only get a 401.
  useEffect(() => {
    if (isAuthLoading) return;
    if (!isAuthenticated || !isVerified) return;
    void refreshFailures();
  }, [isAuthenticated, isAuthLoading, isVerified, refreshFailures, userId]);

  /**
   * A publish that did not start. A 409 "Reconnect @user before publishing" reads as that
   * sentence, not as "POST /api/publish-tasks/batch → 409: ..."; a delivery claim conflict
   * says where to undo it ("This post has a delivery scheduled for that account" alone left
   * the user at a dead end) and stays long enough to act on.
   */
  const toastStartFailure = useCallback((err: unknown) => {
    if (err instanceof ApiError && err.status === 429) {
      toast.error(intl.formatMessage({
        id: "publish.toast.too_many_in_progress",
        defaultMessage: "Too many posts in progress, try again shortly",
      }));
    } else if (isDeliveryClaimConflict(err)) {
      toast.error(apiErrorText(err, intl)!, {
        description: intl.formatMessage({
          id: "publish.toast.delivery_conflict_next_step",
          defaultMessage: "Cancel that delivery on this post first, then publish now.",
        }),
        duration: 10_000,
      });
    } else {
      toast.error(
        apiErrorText(err, intl) ??
          intl.formatMessage({ id: "publish.toast.start_failed", defaultMessage: "Failed to start publishing" }),
      );
    }
  }, [intl]);

  const dispatchPublish = useCallback(async (
    postId: string,
    connectionId: string,
    text: string,
    platform: string,
    topicTag?: string,
    communityId?: string,
    shareWithFollowers?: boolean,
    onSuccess?: () => void,
    source?: PublishSource,
    parts?: string[],
    isGhost?: boolean,
  ) => {
    const owner = captureOwner();
    if (!isCurrentOwner(owner)) return false;
    const platformLabel = platformName(platform, "Threads");

    try {
      // Ghost posts are single-part by definition — never forward thread parts.
      const publishParts = isGhost ? undefined : parts;
      const result = await createPublishTask(postId, connectionId, text, platform, topicTag, communityId, shareWithFollowers, publishParts, isGhost);
      if (!isCurrentOwner(owner)) return false;
      const toastId = toast.loading(
        intl.formatMessage(
          { id: "publish.toast.publishing_to", defaultMessage: "Publishing to {platform}..." },
          { platform: platformLabel },
        ),
        { duration: Infinity },
      );
      setActiveTasks((prev) => [
        ...prev,
        { taskId: result.task_id, toastId, platform, postId, connectionId, text, topicTag, communityId, shareWithFollowers, isGhost, source, onSuccess },
      ]);
      return true;
    } catch (err) {
      if (!isCurrentOwner(owner)) return false;
      // A legacy OAuth 1.0a X account (blocked by the OAuth 2.0 migration) returns
      // 409 x_reauth_required — the global handler already opened the reconnect
      // modal, so don't also raise a raw error toast. Check first.
      if (isXReauthError(err)) {
        // handled by the global X reconnect modal
      } else if (isLimitError(err)) {
        // A structured plan-limit 429/403 (e.g. publishing_limit) already triggered
        // the global upgrade dialog — don't double-toast. Check this BEFORE the
        // generic 429 branch, since a limit error is also status 429.
        // handled by the global upgrade dialog
      } else {
        toastStartFailure(err);
      }
      return false;
    }
  }, [intl, toastStartFailure, captureOwner, isCurrentOwner, setActiveTasks]);

  const dispatchBatch = useCallback(async (
    postId: string,
    connectionIds: string[],
    onSuccess?: () => void,
    retryTaskIds?: string[],
    onAccepted?: (batch: PublishBatchResponse) => void,
  ): Promise<boolean> => {
    const owner = captureOwner();
    if (!isCurrentOwner(owner)) return false;
    try {
      const result = await createPublishBatch(postId, connectionIds, retryTaskIds);
      if (!isCurrentOwner(owner)) return false;
      const batch: ActiveBatch = {
        batchId: result.batch_id,
        taskIds: result.tasks.map((task) => task.task_id),
        postId,
        connectionIds,
        toastId: toast.loading(
          intl.formatMessage(
            {
              id: "publish.toast.publishing_to_accounts",
              defaultMessage: "Publishing to {count, plural, one {# channel} other {# channels}}...",
            },
            { count: connectionIds.length },
          ),
          { duration: Infinity },
        ),
        onSuccess,
      };
      setActiveBatches((previous) => {
        const next = [...previous, batch];
        persistBatches(next);
        return next;
      });
      onAccepted?.(result);
      return true;
    } catch (err) {
      if (!isCurrentOwner(owner)) return false;
      if (isXReauthError(err) || isLimitError(err)) return false;
      toastStartFailure(err);
      // A Retry the server refuses with 409 (that account already has this post, or a
      // later delivery superseded it) means the failure list is stale: reread it so the
      // pop-up, the badge and the card strips drop the row instead of offering Retry again.
      if (retryTaskIds?.length && err instanceof ApiError && err.status === 409) {
        void refreshFailures();
        window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId } }));
      }
      return false;
    }
  }, [intl, persistBatches, toastStartFailure, captureOwner, isCurrentOwner, setActiveBatches, refreshFailures]);

  useSingleTaskPolling(state, dispatchPublish, intl);
  useBatchPolling(state, intl, refreshFailures, setBatchResult, setResultsOpen);

  const retryFailed = useCallback(async () => {
    if (!batchResult) return;
    const failed = batchResult.results.filter(
      (result) =>
        result.status === "failed" &&
        !!result.connection_id &&
        !!result.publish_task_id,
    );
    if (failed.length === 0) return;
    setResultsOpen(false);
    const accepted = await dispatchBatch(
      batchResult.postId,
      failed.map((result) => result.connection_id!),
      undefined,
      failed.map((result) => result.publish_task_id!),
    );
    if (accepted) void refreshFailures();
  }, [batchResult, dispatchBatch, refreshFailures]);

  const retryFailureGroup = useCallback(async (group: PublishFailureGroup) => {
    const owner = captureOwner();
    const resumable = group.tasks.filter(
      (task) => !!task.connection_id && !!task.publish_task_id,
    );
    if (resumable.length === 0) return;

    setRetryingPostId(group.post_id);
    try {
      const accepted = await dispatchBatch(
        group.post_id,
        resumable.map((task) => task.connection_id!),
        undefined,
        resumable.map((task) => task.publish_task_id!),
      );
      if (accepted && isCurrentOwner(owner)) {
        setFailureGroups((previous) => previous.filter(
          (item) => item.post_id !== group.post_id,
        ));
        if (failureGroups.length === 1) setFailuresOpen(false);
        void refreshFailures();
      }
    } finally {
      if (isCurrentOwner(owner)) setRetryingPostId(null);
    }
  }, [dispatchBatch, failureGroups.length, refreshFailures, captureOwner, isCurrentOwner]);

  // Retrying is not always possible — a batch retry to an account whose token
  // expired is rejected with 409 before it starts — so a failure must also be
  // clearable by hand, or the badge is permanent.
  const dismissFailures = useCallback(async (postId?: string) => {
    const owner = captureOwner();
    const remaining = postId
      ? failureGroups.filter((group) => group.post_id !== postId)
      : [];
    setFailureGroups(remaining);
    if (remaining.length === 0) setFailuresOpen(false);
    try {
      await dismissPublishFailures(postId);
      // The lists, the calendar and the cards' strips read the failures too: they reload.
      window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId } }));
    } catch {
      if (!isCurrentOwner(owner)) return;
      toast.error(
        intl.formatMessage({
          id: "publish.toast.dismiss_failed",
          defaultMessage: "Could not dismiss the failure, try again",
        }),
      );
      void refreshFailures();
    }
  }, [failureGroups, intl, refreshFailures, captureOwner, isCurrentOwner]);

  const activeConnectionIdsByPost = useMemo(() => {
    const grouped: Record<string, Set<string>> = {};
    for (const task of activeTasks) {
      (grouped[task.postId] ??= new Set()).add(task.connectionId);
    }
    for (const batch of activeBatches) {
      const target = (grouped[batch.postId] ??= new Set());
      batch.connectionIds.forEach((id) => target.add(id));
    }
    return Object.fromEntries(
      Object.entries(grouped).map(([postId, ids]) => [postId, [...ids]]),
    );
  }, [activeTasks, activeBatches]);
  const failureCount = failureGroups.reduce(
    (total, group) => total + group.tasks.length,
    0,
  );
  const activeCount = activeTasks.length + activeBatches.reduce((sum, batch) => sum + batch.taskIds.length, 0);
  // The keyed sidecar publishes this snapshot to the stable application
  // provider. Keep it stable when that publication rerenders the parent.
  const value = useMemo<PublishTaskContextType>(() => ({
    dispatchPublish, dispatchBatch, activeCount, activeConnectionIdsByPost, dismissFailures,
  }), [dispatchPublish, dispatchBatch, activeCount, activeConnectionIdsByPost, dismissFailures]);

  return {
    value,
    batchResult, resultsOpen, setResultsOpen, retryFailed, failureCount,
    failuresOpen, setFailuresOpen, failureGroups, retryingPostId, retryFailureGroup, dismissFailures,
  };
}

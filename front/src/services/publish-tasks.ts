import { apiRequest, openTikTokPreview } from "./api";

import type { DeliveryNote, DeliveryStage } from "@/types/scheduled-post";

export interface PublishTaskResponse {
  task_id: string;
  platform: string;
  publish_task_id?: string;
  connection_id?: string;
  batch_id?: string;
}

export interface PublishBatchResponse {
  batch_id: string;
  tasks: PublishTaskResponse[];
  /** TikTok was asked beside other accounts: those are publishing, TikTok waits here. */
  tiktok_preview_url?: string | null;
}

export interface PublishTaskStatus {
  task_id: string;
  status: "processing" | "completed" | "failed";
  platform: string;
  permalink?: string;
  /** Fixed English text for API clients; the web app words `failure_code` instead. */
  error?: string;
  /** Why it failed (`back/app/services/publish_failure_codes.py`); null on old rows. */
  failure_code?: string | null;
  /** Why the platform refused the media, beside `client_error`; null when unknown. */
  media_reason?: string | null;
  published_part_count?: number | null;
  part_count?: number | null;
  /** A `processing` thread whose next part waits for its delay: when it goes out (ISO). */
  next_part_at?: string | null;
  /** A `processing` upload the network takes over several runs (`back/app/services/publish/async_delivery.py` `stage`). */
  delivery_stage?: DeliveryStage | null;
  /** A completed task's note for its owner (`async_delivery.note`): YouTube refused its cover. */
  delivery_note?: DeliveryNote | null;
  is_auth_error?: boolean;
  publish_task_id?: string;
  connection_id?: string;
  batch_id?: string;
  /** The post it published; on a failed task also that post's status now (null when gone). */
  post_id?: string | null;
  post_status?: string | null;
  platform_username?: string;
  /** Completed, then deleted from its platform by Postory ("Delete from X"): no permalink. */
  platform_deleted?: boolean;
}

export interface PublishTasksStatusResponse {
  tasks: PublishTaskStatus[];
}

export interface PublishFailureGroup {
  post_id: string;
  post_status: string;
  tasks: PublishTaskStatus[];
}

export interface PublishFailuresResponse {
  groups: PublishFailureGroup[];
}

export async function createPublishTask(
  postId: string,
  connectionId: string,
  text: string,
  platform: string,
  topicTag?: string,
  communityId?: string,
  shareWithFollowers?: boolean,
  parts?: string[],
  isGhost?: boolean,
): Promise<PublishTaskResponse> {
  return apiRequest<PublishTaskResponse>("/api/publish-tasks/", {
    method: "POST",
    body: {
      post_id: postId,
      connection_id: connectionId,
      text,
      platform,
      topic_tag: topicTag || undefined,
      community_id: communityId || undefined,
      share_with_followers: shareWithFollowers || false,
      is_ghost: isGhost || false,
      // Thread reply chain (part 1 first). Omitted for single posts.
      parts: parts && parts.length > 1 ? parts : undefined,
    },
  });
}

export async function createPublishBatch(
  postId: string,
  connectionIds: string[],
  retryTaskIds?: string[],
): Promise<PublishBatchResponse> {
  const response = await apiRequest<PublishBatchResponse>("/api/publish-tasks/batch", {
    method: "POST",
    body: {
      post_id: postId,
      connection_ids: connectionIds,
      retry_task_ids: retryTaskIds,
    },
  });
  openTikTokPreview(response.tiktok_preview_url);
  return response;
}

export async function getPublishTasksStatus(
  taskIds: string[],
  batchId?: string,
): Promise<PublishTasksStatusResponse> {
  const search = new URLSearchParams();
  if (taskIds.length > 0) search.set("task_ids", taskIds.join(","));
  if (batchId) search.set("batch_id", batchId);
  const params = search.size ? `?${search.toString()}` : "";
  return apiRequest<PublishTasksStatusResponse>(`/api/publish-tasks/status${params}`, {
    method: "GET",
  });
}

export async function getPublishFailures(): Promise<PublishFailuresResponse> {
  return apiRequest<PublishFailuresResponse>("/api/publish-tasks/failures", {
    method: "GET",
  });
}

// Clears failures the user has no intention of retrying — the only way out when
// the retry itself is blocked (e.g. the account has to be reconnected first).
// Omit postId to dismiss every outstanding failure.
export async function dismissPublishFailures(
  postId?: string,
): Promise<{ dismissed: number }> {
  return apiRequest<{ dismissed: number }>("/api/publish-tasks/failures/dismiss", {
    method: "POST",
    body: { post_id: postId ?? null },
  });
}

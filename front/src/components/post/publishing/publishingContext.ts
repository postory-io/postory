"use client";

import { createContext, useContext } from "react";
import type { PublishBatchResponse, PublishTaskStatus } from "@/services/publish-tasks";

export type PublishSource = "chat" | "posts" | "manual";

export interface ActiveTask {
  taskId: string;
  toastId: string | number;
  platform: string;
  postId: string;
  connectionId: string;
  text: string;
  topicTag?: string;
  communityId?: string;
  shareWithFollowers?: boolean;
  isGhost?: boolean;
  source?: PublishSource;
  onSuccess?: () => void;
  /** Its thread waits for its next part: the toast has said so and closed, only a failure speaks again. */
  quiet?: boolean;
}

export interface ActiveBatch {
  batchId: string;
  taskIds: string[];
  postId: string;
  connectionIds: string[];
  toastId: string | number;
  onSuccess?: () => void;
  /** As `ActiveTask.quiet`; kept over a reload, so it resumes with no toast. */
  quiet?: boolean;
}

export interface BatchResult {
  postId: string;
  results: PublishTaskStatus[];
}

export interface PublishTaskContextType {
  dispatchPublish: (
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
  ) => Promise<boolean>;
  dispatchBatch: (
    postId: string,
    connectionIds: string[],
    onSuccess?: () => void,
    retryTaskIds?: string[],
    onAccepted?: (batch: PublishBatchResponse) => void,
  ) => Promise<boolean>;
  activeCount: number;
  activeConnectionIdsByPost: Record<string, string[]>;
  /** Clear a post's failed Publish now deliveries (every post's with none), as the failures dialog's Dismiss. */
  dismissFailures: (postId?: string) => Promise<void>;
}

export const EMPTY_PUBLISH_TASK_VALUE: PublishTaskContextType = {
  dispatchPublish: async () => false,
  dispatchBatch: async () => false,
  activeCount: 0,
  activeConnectionIdsByPost: {},
  dismissFailures: async () => {},
};

export const PublishTaskContext = createContext<PublishTaskContextType>(EMPTY_PUBLISH_TASK_VALUE);

export function usePublishTask() {
  return useContext(PublishTaskContext);
}


export const PUBLISH_BATCH_FINISHED_EVENT = "postory:publish-batch-finished";

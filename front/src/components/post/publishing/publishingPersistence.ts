import { safeLocalStorage } from "@/lib/safeStorage";

export const LEGACY_ACTIVE_BATCHES_KEY = "postory-active-publish-batches";

export function activeBatchesKey(userId: string): string {
  return `${LEGACY_ACTIVE_BATCHES_KEY}:${userId}`;
}

/** Account switching drops the outgoing owner's resumable browser state. */
export function forgetPublishBatches(userId: string) {
  safeLocalStorage.removeItem(activeBatchesKey(userId));
}

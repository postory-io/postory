"use client"

/**
 * Open publish failures, read by the cards themselves.
 *
 * A partially published post is archived as if it were done, so the only place
 * a user could see the misses was the global "N failed publishes" button. The
 * card needs the same data, and `PublishTaskProvider` does not expose it — so
 * this module owns one shared read of `/publish-tasks/failures` for the whole
 * list: one request no matter how many cards subscribe, refreshed when a batch
 * finishes.
 */
import { useEffect, useSyncExternalStore } from "react"

import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/PublishTaskProvider"
import { getPublishFailures, type PublishFailureGroup } from "@/services/publish-tasks"

/** How long a read stays fresh, so N cards mounting cause one request. */
const FRESH_MS = 30_000

let groups: PublishFailureGroup[] = []
let loadedAtMs = 0
let inFlight: Promise<void> | null = null
const listeners = new Set<() => void>()

function emit() {
  for (const listener of [...listeners]) listener()
}

/** Test seam + the retry path's optimistic clear. */
export function resetPostFailureGroups(next: PublishFailureGroup[] = []) {
  groups = next
  loadedAtMs = next.length > 0 ? Date.now() : 0
  emit()
}

/** Drop one post's failures locally, before the server round-trip lands. */
export function dropPostFailureGroup(postId: string) {
  const next = groups.filter((group) => group.post_id !== postId)
  if (next.length === groups.length) return
  groups = next
  emit()
}

export async function refreshPostFailureGroups(force = false): Promise<void> {
  if (inFlight) return inFlight
  if (!force && loadedAtMs > 0 && Date.now() - loadedAtMs < FRESH_MS) return
  inFlight = (async () => {
    try {
      const res = await getPublishFailures()
      groups = res?.groups ?? []
      loadedAtMs = Date.now()
      emit()
    } catch {
      // A card with no failure strip is the honest fallback.
    } finally {
      inFlight = null
    }
  })()
  return inFlight
}

function subscribe(onStoreChange: () => void) {
  listeners.add(onStoreChange)
  return () => { listeners.delete(onStoreChange) }
}

/** Stable between emits — every write replaces the array. */
function snapshot(): PublishFailureGroup[] {
  return groups
}

/**
 * The open failure group for one post, or undefined. `enabled` is false on the
 * tabs where the strip has nothing to say (a post still in Drafts or Scheduled
 * keeps its own delivery chips), and no request is made then.
 */
export function usePostFailureGroup(
  postId: string,
  enabled: boolean,
): PublishFailureGroup | undefined {
  const all = useSyncExternalStore(subscribe, snapshot, snapshot)

  useEffect(() => {
    if (!enabled) return
    void refreshPostFailureGroups()
    const onBatchFinished = () => { void refreshPostFailureGroups(true) }
    window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, onBatchFinished)
    return () => window.removeEventListener(PUBLISH_BATCH_FINISHED_EVENT, onBatchFinished)
  }, [enabled])

  return enabled ? all.find((group) => group.post_id === postId) : undefined
}

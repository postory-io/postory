"use client"

import { useCallback, useEffect, useRef } from "react"
import type { PostMediaResponse } from "@/services/media"
import type { UploadItem } from "./mediaUploadItems"

interface QueueCallbacks<Item extends UploadItem> {
  upload: (item: Item, onProgress: (percent: number) => void, signal: AbortSignal) => Promise<PostMediaResponse>
  onProgress: (item: Item, percent: number) => void
  onSuccess: (item: Item, media: PostMediaResponse) => void
  onError: (item: Item, error: unknown) => void
}

/**
 * Bounded transport scheduling; each facade owns its post/part and visible state.
 *
 * Successes are handed over in the order the files were picked, never in the
 * order their uploads finish: every facade appends a finished file, so a later
 * file that finished first would take an earlier one's place (a carousel's
 * cover and story). A finished file waits until every file picked before it has
 * finished, failed or been canceled; a failure is handed over at once.
 */
export function useMediaUploadQueue<Item extends UploadItem>(callbacks: QueueCallbacks<Item>) {
  const latest = useRef(callbacks)
  const state = useRef({
    mounted: true,
    generation: 0,
    nextToken: 0,
    pending: [] as Array<{ item: Item; token: number; generation: number }>,
    active: new Map<number, Item>(),
    controllers: new Map<number, AbortController>(),
    owners: new Map<string, number>(),
    /** Tokens still owed a hand-over, in pick order. */
    order: [] as number[],
    /** Finished successes waiting for an earlier token (the file is on the post already). */
    held: new Map<number, { deliver: () => void; item: Item; media: PostMediaResponse }>(),
    /** Each started upload until it settles (`abortAll` waits for them). */
    running: new Map<number, Promise<{ item: Item; media: PostMediaResponse }>>(),
  })
  useEffect(() => { latest.current = callbacks }, [callbacks])
  useEffect(() => {
    const current = state.current
    current.mounted = true
    return () => {
      current.mounted = false
      current.generation++
      current.pending = []
      current.owners.clear()
      current.order = []
      current.held.clear()
    }
  }, [])

  /** Hand over every held success no earlier token still waits ahead of. */
  const flush = useCallback(() => {
    const current = state.current
    while (current.order.length > 0 && current.held.has(current.order[0])) {
      const token = current.order.shift()!
      const { deliver } = current.held.get(token)!
      current.held.delete(token)
      deliver()
    }
  }, [])

  const drain = useCallback(function drainQueue() {
    const current = state.current
    while (current.mounted && current.active.size < 3 && current.pending.length > 0) {
      const job = current.pending.shift()!
      const handlers = latest.current
      current.active.set(job.token, job.item)
      const controller = new AbortController()
      current.controllers.set(job.token, controller)
      const live = () => current.mounted && job.generation === current.generation
      const releaseIdentity = () => {
        if (current.owners.get(job.item.id) === job.token) current.owners.delete(job.item.id)
      }
      let promise: Promise<PostMediaResponse>
      try {
        promise = handlers.upload(job.item, (percent) => {
          if (live()) handlers.onProgress(job.item, percent)
        }, controller.signal)
      } catch (error) {
        promise = Promise.reject(error)
      }
      const tracked = promise.then((media) => ({ item: job.item, media }))
      tracked.catch(() => {}) // a failure is handled below; this copy only waits
      current.running.set(job.token, tracked)
      promise.then((media) => {
        releaseIdentity()
        if (!live()) return
        const deliver = () => { if (live()) handlers.onSuccess(job.item, media) }
        // Canceled while in flight: it keeps no place in the order.
        if (!current.order.includes(job.token)) return deliver()
        current.held.set(job.token, { deliver, item: job.item, media })
        flush()
      }).catch((error: unknown) => {
        releaseIdentity()
        current.order = current.order.filter((token) => token !== job.token)
        if (live() && !controller.signal.aborted) handlers.onError(job.item, error)
        flush()
      }).finally(() => {
        current.active.delete(job.token)
        current.controllers.delete(job.token)
        current.running.delete(job.token)
        drainQueue()
      })
    }
  }, [flush])

  const enqueue = useCallback((items: Item[]): Item[] => {
    const current = state.current
    if (!current.mounted) return []
    const accepted = items.filter((item) => {
      if (current.owners.has(item.id)) return false
      const token = current.nextToken++
      current.owners.set(item.id, token)
      current.order.push(token)
      current.pending.push({ item, token, generation: current.generation })
      return true
    })
    drain()
    return accepted
  }, [drain])

  // Cancellation removes queued work. Already-started PUTs retain the existing
  // completion behavior; transport abort/refund policy is not owned by this hook.
  // A canceled file, queued or in flight, no longer holds back the files after it.
  const cancel = useCallback((matches: (item: Item) => boolean) => {
    const current = state.current
    const canceled = new Set<number>()
    current.pending = current.pending.filter((job) => {
      if (!matches(job.item)) return true
      canceled.add(job.token)
      if (current.owners.get(job.item.id) === job.token) current.owners.delete(job.item.id)
      return false
    })
    for (const [token, item] of current.active) {
      if (matches(item)) {
        canceled.add(token)
        current.controllers.get(token)?.abort()
      }
    }
    if (canceled.size === 0) return
    current.order = current.order.filter((token) => !canceled.has(token))
    for (const token of canceled) {
      const held = current.held.get(token)
      if (!held) continue
      current.held.delete(token)
      held.deliver()
    }
    flush()
  }, [flush])

  const reset = useCallback(() => {
    const current = state.current
    current.generation++
    current.pending = []
    current.owners.clear()
    current.order = []
    current.held.clear()
    // Old requests still occupy physical slots until they settle. Their late
    // results cannot repopulate a new/reset composer or decrement a new queue.
  }, [])

  /**
   * Stop every file for good (edit-mode Discard): queued ones
   * never start, in-flight ones are aborted, nothing more reaches the facade.
   * Settles once every started upload has, with each file that is on the post
   * anyway (finished and held, or confirmed before its abort took) — the
   * caller takes those off.
   */
  const abortAll = useCallback(async (): Promise<Array<{ item: Item; media: PostMediaResponse }>> => {
    const current = state.current
    const landed = [...current.held.values()].map(({ item, media }) => ({ item, media }))
    const running = [...current.running.values()]
    current.generation++
    current.pending = []
    current.owners.clear()
    current.order = []
    current.held.clear()
    for (const controller of current.controllers.values()) controller.abort()
    const settled = await Promise.allSettled(running)
    for (const result of settled) if (result.status === "fulfilled") landed.push(result.value)
    return [...new Map(landed.map((done) => [done.media.id, done])).values()]
  }, [])

  return { enqueue, cancel, reset, abortAll }
}

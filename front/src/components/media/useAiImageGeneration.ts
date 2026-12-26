"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { ApiError, isLimitError } from "@/services/api"
import { reportClientError } from "@/lib/reportClientError"
import { notifyCreditsSpent } from "@/services/usage"
import {
  generateAiImage,
  getAiImageGeneration,
  getAiImageModels,
  type AiImageGeneration,
  type AiImageModels,
  type AiImageReference,
  type GenerateAiImageInput,
} from "@/services/aiImages"
import { AI_IMAGE_START_REFUSALS } from "./aiImageText"
import { summarizeTakes, takeIds } from "./aiVariants"

/** How often the dialog asks how the generation is going. */
const POLL_MS = 2000
/** The server closes a generation after 5 minutes; the dialog stops asking a bit later. */
const POLL_GIVE_UP_MS = 6 * 60 * 1000

export type AiImagePhase =
  | { kind: "idle" }
  | { kind: "working"; generation: AiImageGeneration | null }
  | { kind: "done"; generation: AiImageGeneration }
  /** `retryAt` (epoch ms): when the hourly limit frees a start, for `rate_limited`. */
  | { kind: "failed"; code: string; retryAt?: number | null }
  /**
   * The wait ran out without an answer from the server: the image may have been
   * made and charged. Only a status check (`recheck`) settles it — never a new start.
   */
  | { kind: "unknown"; id: string }

/**
 * The generate route's per-account hourly cap (`code: "rate_limited"`, the 429
 * handler in `back/app/main.py`): when it frees a start (epoch ms; null when the
 * server gave no `retry_after`), or undefined for any other error.
 */
export function rateLimitedUntil(err: unknown, now: number = Date.now()): number | null | undefined {
  if (!(err instanceof ApiError) || err.status !== 429 || err.code !== "rate_limited") return undefined
  const seconds = err.body?.retry_after
  return typeof seconds === "number" && Number.isFinite(seconds) && seconds > 0 ? now + seconds * 1000 : null
}

/**
 * Coded refusals of a start that do not say whether a generation holds its key: the hourly limit and view mode's wall
 * answer before the server looks the key up, `queue_unavailable` after its row was written.
 */
const KEY_UNPROVEN: ReadonlySet<string> = new Set(["rate_limited", "subscription_required", "queue_unavailable"])

/**
 * Whether a refused start left no generation under its key, so the next press may take a new one: a limit, or one of
 * the route's `refusals`, said after the server looked the key up. Anything else keeps the key: a start accepted
 * earlier, its answer lost, may hold it and be paid for.
 */
export function startLeftNothing(err: unknown, refusals: ReadonlySet<string>): boolean {
  if (!(err instanceof ApiError) || !err.code || KEY_UNPROVEN.has(err.code)) return false
  return isLimitError(err) || refusals.has(err.code)
}

interface StartInput {
  /** None: the media library (`folderId`). */
  postId?: string | null
  folderId?: string | null
  segmentId?: string | null
  unplaced?: boolean
  prompt: string
  model: string
  aspect: string
  /** The press's key when the caller keeps one (a chat card's click); else a fresh one. */
  idempotencyKey?: string
  /** Input photos, in order. */
  references?: AiImageReference[]
  /** A media of this post the new image takes the place of (an edit, a regenerate). */
  replaceMediaId?: string | null
  /** Where it was asked from (analytics only). */
  source?: GenerateAiImageInput["source"]
  /** The part's current text: the prompt is written from it and the words. */
  postText?: string | null
  /** The skills it follows (their ids; `skill_ids`). */
  skillIds?: string[] | null
  /** Takes of this ask, 1–4: each its own generation, followed here. */
  variants?: number
}

/** A start the server refused with a code the dialog words (a photo gone, too many): nothing was sent. */
export function refusedStartCode(err: unknown): string | null {
  return err instanceof ApiError && err.status === 422 && err.code && AI_IMAGE_START_REFUSALS.has(err.code) ? err.code : null
}

/** One take of a start (`variants`): its generation's id and how it is going. */
export interface AiImageTake {
  id: string
  phase: AiImagePhase
}

/** A generation's phase once the server answered it: null while it is still being made. */
function settledPhase(generation: AiImageGeneration): AiImagePhase | null {
  if (generation.status === "succeeded") return { kind: "done", generation }
  if (generation.status === "failed") return { kind: "failed", code: generation.error_code ?? "internal_error" }
  return null
}

/**
 * The AI image dialog's state: the models (loaded on open), one start at a time — with a
 * fresh idempotency key per press (a press after a lost answer keeps the lost one's), of one take
 * or several (`variants`, each its own generation, polled by its id until it is
 * done) — and what came of it: `phase` the set as one (`summarizeTakes`; one take is itself), `takes` each. A credit shortfall is the global
 * upgrade dialog's (apiRequest raises it); it leaves the dialog idle.
 */
export function useAiImageGeneration(open: boolean) {
  const [models, setModels] = useState<AiImageModels | null>(null)
  const [modelsError, setModelsError] = useState(false)
  /** The start's own state before the server answered with its takes: idle, being sent, refused. */
  const [head, setHead] = useState<AiImagePhase>({ kind: "idle" })
  const [takes, setTakes] = useState<AiImageTake[]>([])
  const alive = useRef(true)
  const pollTimers = useRef(new Set<ReturnType<typeof setTimeout>>())
  /** The start being followed; a reset or a new one stops the old loops. */
  const current = useRef(0)
  // The start whose answer was lost: what was asked, and the key it was sent with.
  const unanswered = useRef<{ ask: string; key: string } | null>(null)

  const fetchModels = useCallback(() => {
    getAiImageModels()
      .then((loaded) => { if (alive.current) setModels(loaded) })
      .catch((err) => {
        reportClientError("load AI image models", err)
        if (alive.current) setModelsError(true)
      })
  }, [])

  const loadModels = useCallback(() => {
    setModelsError(false)
    fetchModels()
  }, [fetchModels])

  const clearTimers = useCallback(() => {
    pollTimers.current.forEach(clearTimeout)
    pollTimers.current.clear()
  }, [])

  // Polling outlives a closed dialog (the image still lands on the post); only
  // unmounting stops it.
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      clearTimers()
    }
  }, [clearTimers])

  useEffect(() => {
    if (open && !models && !modelsError) fetchModels()
  }, [open, models, modelsError, fetchModels])

  const setTake = useCallback((id: string, phase: AiImagePhase) => {
    setTakes((prev) => prev.map((take) => (take.id === id ? { id, phase } : take)))
  }, [])

  /** A take's answer: a made image is charged, so the sidebar balance refetches. */
  const settle = useCallback((id: string, generation: AiImageGeneration): boolean => {
    const settled = settledPhase(generation)
    setTake(id, settled ?? { kind: "working", generation })
    if (settled?.kind === "done") notifyCreditsSpent()
    return settled !== null
  }, [setTake])

  /** Ask every POLL_MS until the take is done, failed, replaced or given up on. */
  const follow = useCallback(async (id: string, run: number) => {
    const startedAt = Date.now()
    while (alive.current && current.current === run) {
      await new Promise<void>((resolve) => {
        const timer = setTimeout(() => { pollTimers.current.delete(timer); resolve() }, POLL_MS)
        pollTimers.current.add(timer)
      })
      if (!alive.current || current.current !== run) return
      try {
        const generation = await getAiImageGeneration(id)
        if (!alive.current || current.current !== run) return
        if (settle(id, generation)) return
      } catch (err) {
        // A missed poll is retried; only giving up ends the wait.
        reportClientError("poll AI image generation", err)
      }
      // No authoritative answer in time: the outcome is unknown, never "nothing charged".
      if (Date.now() - startedAt > POLL_GIVE_UP_MS) return setTake(id, { kind: "unknown", id })
    }
  }, [settle, setTake])

  /** Start one (of `variants` takes); the generation the server answered with (null when none was started). */
  const start = useCallback(async (input: StartInput): Promise<AiImageGeneration | null> => {
    const run = ++current.current
    clearTimers()
    setTakes([])
    setHead({ kind: "working", generation: null })
    try {
      // A start whose answer never came may be running and paid for: the same ask again carries the same key.
      const ask = JSON.stringify(input)
      if (unanswered.current?.ask !== ask) unanswered.current = { ask, key: input.idempotencyKey ?? crypto.randomUUID() }
      const generation = await generateAiImage({ ...input, idempotencyKey: unanswered.current.key })
      unanswered.current = null
      if (!alive.current || current.current !== run) return generation
      const ids = takeIds(generation)
      const first = settledPhase(generation)
      setTakes(ids.map((id) => ({
        id, phase: id === generation.id ? first ?? { kind: "working", generation } : { kind: "working", generation: null },
      })))
      if (first?.kind === "done") notifyCreditsSpent()
      ids.forEach((id) => { if (id !== generation.id || !first) void follow(id, run) })
      return generation
    } catch (err) {
      if (startLeftNothing(err, AI_IMAGE_START_REFUSALS)) unanswered.current = null
      if (isLimitError(err)) {
        setHead({ kind: "idle" })
        return null
      }
      const retryAt = rateLimitedUntil(err)
      // The hourly cap on starts: expected, said with when to try again.
      if (retryAt !== undefined) {
        setHead({ kind: "failed", code: "rate_limited", retryAt })
        return null
      }
      // A photo that can't be used (gone, a video, one too many): said by its code; nothing was sent.
      const refused = refusedStartCode(err)
      if (refused) {
        setHead({ kind: "failed", code: refused })
        return null
      }
      reportClientError("start AI image generation", err)
      setHead({ kind: "failed", code: "start_failed" })
      throw err
    }
  }, [follow, clearTimers])

  /** Ask again about the takes whose outcome is unknown (`id` alone when it is none of them). */
  const recheck = useCallback((id: string) => {
    const run = ++current.current
    clearTimers()
    const unknown = takes.filter((take) => take.phase.kind === "unknown" || take.phase.kind === "working").map((take) => take.id)
    const ids = unknown.length ? unknown : [id]
    setTakes((prev) => (prev.length
      ? prev.map((take) => (ids.includes(take.id) ? { id: take.id, phase: { kind: "working", generation: null } } : take))
      : ids.map((each) => ({ id: each, phase: { kind: "working", generation: null } }))))
    ids.forEach((each) => void follow(each, run))
  }, [follow, clearTimers, takes])

  const reset = useCallback(() => {
    current.current += 1
    clearTimers()
    setTakes([])
    setHead({ kind: "idle" })
  }, [clearTimers])

  const phase = takes.length ? summarizeTakes(takes.map((take) => take.phase)) : head
  return { models, modelsError, loadModels, phase, takes, start, recheck, reset }
}

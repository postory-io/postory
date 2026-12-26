"use client"

import { useCallback, useContext, useEffect, useRef, useState } from "react"

import { AuthContext } from "@/contexts/AuthContext"
import { reportClientError } from "@/lib/reportClientError"
import { ApiError, isLimitError } from "@/services/api"
import {
  generateAiVideo,
  getAiVideoGeneration,
  getAiVideoModels,
  type AiVideoGeneration,
  type AiVideoModels,
  type GenerateAiVideoInput,
} from "@/services/aiVideos"
import { notifyCreditsSpent } from "@/services/usage"

import { AI_VIDEO_START_REFUSALS } from "./aiVideoText"
import { summarizeTakes, takeIds } from "./aiVariants"
import { rateLimitedUntil, startLeftNothing } from "./useAiImageGeneration"

/** How often the dialog asks how the video is going. */
export const VIDEO_POLL_MS = 3000
/** The server gives up on the slowest video after 55 minutes; the dialog stops asking a bit later. */
export const VIDEO_POLL_GIVE_UP_MS = 60 * 60 * 1000

export type AiVideoPhase =
  | { kind: "idle" }
  | { kind: "working"; generation: AiVideoGeneration | null }
  | { kind: "done"; generation: AiVideoGeneration }
  /** `retryAt`: when the hourly limit frees a start; `issue`: a post's media rule, in the server's words;
   * `limit`: how many videos can be made at once; `replacement`: the model standing in for a retired one (`model_retired`). */
  | { kind: "failed"; code: string; retryAt?: number | null; limit?: number | null; issue?: string | null; replacement?: string | null; generation?: AiVideoGeneration | null }
  /** The wait ran out with the video still being made: only a status check settles it, never a new start. */
  | { kind: "unknown"; id: string }

/**
 * The models and templates, read once per page for every reader of the same account and provider settings (a
 * subscription's model is listed only while its provider is on); a failed read is asked again next time.
 */
const catalogues = new Map<string, Promise<AiVideoModels>>()
let cataloguesScope: string | null = null

/** Forget the page's read: Settings calls it when a provider is switched (and tests). */
export function resetAiVideoModelsCache(): void {
  catalogues.clear()
  cataloguesScope = null
}

function loadCatalogue(signature: string): Promise<AiVideoModels> {
  if (cataloguesScope !== signature) {
    catalogues.clear()
    cataloguesScope = signature
  }
  let request = catalogues.get(signature)
  if (!request) {
    request = getAiVideoModels().catch((err: unknown) => {
      catalogues.delete(signature)
      throw err
    })
    catalogues.set(signature, request)
  }
  return request
}

/**
 * The generations some window of this page follows or has delivered: two windows of one post never bring the same
 * clip. An unfinished one is let go when its window unmounts.
 */
const followed = new Set<string>()

/** The account and every provider flag: turning a subscription on or off reads the models again. */
function useCatalogueSignature(): string {
  const user = useContext(AuthContext)?.user
  const flags = Object.entries(user?.local_subscriptions ?? {}).filter(([, on]) => on === true).map(([key]) => key).sort().join(",")
  return `${user?.id ?? "guest"}:${!!user?.local_ai_available}:${flags}`
}

/** What a limit's refusal of a start says of itself: when the hourly one frees the next, how many run at once. */
export interface VideoStartLimits { retryAt: number | null; limit: number | null }

export function videoStartLimits(err: unknown): VideoStartLimits {
  const limit = err instanceof ApiError && err.code === "too_many_running" ? err.body?.limit : null
  return { retryAt: rateLimitedUntil(err) ?? null, limit: typeof limit === "number" ? limit : null }
}

/** A start the server refused with a code the dialog words: nothing was sent or paid. */
function refusal(err: unknown): { code: string; issue: string | null; replacement: string | null } | null {
  if (!(err instanceof ApiError) || (err.status !== 422 && err.status !== 429 && err.status !== 404 && err.status !== 503)) return null
  if (!err.code || !AI_VIDEO_START_REFUSALS.has(err.code)) return null
  const issues = err.detailData?.issues
  const first = Array.isArray(issues) ? (issues[0] as { message?: unknown } | undefined) : undefined
  const replacement = err.detailData?.replacement ?? err.body?.replacement
  return { code: err.code, issue: typeof first?.message === "string" ? first.message : null, replacement: typeof replacement === "string" ? replacement : null }
}

/** One take of a start (`variants`): its generation's id and how it is going. */
export interface AiVideoTake {
  id: string
  phase: AiVideoPhase
}

/** A generation's phase once the server answered it: null while it is still being made. */
function settledPhase(generation: AiVideoGeneration): AiVideoPhase | null {
  if (generation.status === "succeeded") return { kind: "done", generation }
  if (generation.status === "failed") return { kind: "failed", code: generation.error_code ?? "internal_error", generation }
  return null
}

/**
 * The Generate video dialog's state: the catalogue (read on open), one start at a
 * time — with a fresh idempotency key per press (a press after a lost answer sends the lost start
 * again), of one take or several (`variants`, each its own generation, polled every 3 s until it is done, failed or 25 minutes passed) — and what
 * came of it: `phase` the set as one (`summarizeTakes`; one take is itself), `takes` each. A credit
 * shortfall is the global upgrade dialog's (apiRequest raises it); it leaves the dialog idle.
 */
export function useAiVideoGeneration(open: boolean) {
  const signature = useCatalogueSignature()
  const [loaded, setLoaded] = useState<{ signature: string; catalogue: AiVideoModels } | null>(null)
  const [failedFor, setFailedFor] = useState<string | null>(null)
  const catalogue = loaded?.signature === signature ? loaded.catalogue : null
  const catalogueError = failedFor === signature
  /** The start's own state before the server answered with its takes: idle, being sent, refused. */
  const [head, setHead] = useState<AiVideoPhase>({ kind: "idle" })
  const [takes, setTakes] = useState<AiVideoTake[]>([])
  const alive = useRef(true)
  const pollTimers = useRef(new Set<ReturnType<typeof setTimeout>>())
  /** The start being followed; a reset or a new one stops the old loops. */
  const current = useRef(0)
  /** The unfinished ones of `followed` that are this window's. */
  const unfinished = useRef(new Set<string>())
  // The start whose answer was lost: what was asked, and what was sent for it with its key.
  const unanswered = useRef<{ ask: string; sent: GenerateAiVideoInput } | null>(null)
  const claim = useCallback((ids: string[]) => ids.forEach((id) => {
    followed.add(id)
    unfinished.current.add(id)
  }), [])

  const fetchCatalogue = useCallback(() => {
    loadCatalogue(signature)
      .then((models) => { if (alive.current) setLoaded({ signature, catalogue: models }) })
      .catch((err) => {
        reportClientError("load AI video models", err)
        if (alive.current) setFailedFor(signature)
      })
  }, [signature])

  const retryCatalogue = useCallback(() => {
    setFailedFor(null)
    fetchCatalogue()
  }, [fetchCatalogue])

  const clearTimers = useCallback(() => {
    pollTimers.current.forEach(clearTimeout)
    pollTimers.current.clear()
  }, [])

  // Polling outlives a closed dialog (the video still lands where it goes); only unmounting stops it.
  useEffect(() => {
    const own = unfinished.current
    alive.current = true
    return () => {
      alive.current = false
      clearTimers()
      own.forEach((id) => followed.delete(id))
      own.clear()
    }
  }, [clearTimers])

  useEffect(() => {
    if (open && !catalogue && !catalogueError) fetchCatalogue()
  }, [open, catalogue, catalogueError, fetchCatalogue])

  const setTake = useCallback((id: string, phase: AiVideoPhase) => {
    setTakes((prev) => prev.map((take) => (take.id === id ? { id, phase } : take)))
  }, [])

  /** A take's answer: a made video is charged, so the sidebar balance refetches. */
  const settle = useCallback((id: string, generation: AiVideoGeneration): boolean => {
    const settled = settledPhase(generation)
    setTake(id, settled ?? { kind: "working", generation })
    if (settled) unfinished.current.delete(id)
    if (settled?.kind === "done") notifyCreditsSpent()
    return settled !== null
  }, [setTake])

  const follow = useCallback(async (id: string, run: number) => {
    const startedAt = Date.now()
    while (alive.current && current.current === run) {
      await new Promise<void>((resolve) => {
        const timer = setTimeout(() => { pollTimers.current.delete(timer); resolve() }, VIDEO_POLL_MS)
        pollTimers.current.add(timer)
      })
      if (!alive.current || current.current !== run) return
      try {
        const generation = await getAiVideoGeneration(id)
        if (!alive.current || current.current !== run) return
        if (settle(id, generation)) return
      } catch (err) {
        // A missed poll is retried; only giving up ends the wait.
        reportClientError("poll AI video generation", err)
      }
      if (Date.now() - startedAt > VIDEO_POLL_GIVE_UP_MS) return setTake(id, { kind: "unknown", id })
    }
  }, [settle, setTake])

  /**
   * Start one (of `variants` takes); the generation the server answered with (null when none was started). `ask`: the
   * user's own request, when `input` adds to it what may differ at the next press (the quote's references).
   */
  const start = useCallback(async (
    input: Omit<GenerateAiVideoInput, "idempotencyKey">, ask: Omit<GenerateAiVideoInput, "idempotencyKey"> = input,
  ): Promise<AiVideoGeneration | null> => {
    const run = ++current.current
    clearTimers()
    setTakes([])
    setHead({ kind: "working", generation: null })
    try {
      // A start whose answer never came may be running and paid for: the same ask again is the same start, key and all.
      const asked = JSON.stringify(ask)
      if (unanswered.current?.ask !== asked) unanswered.current = { ask: asked, sent: { ...input, idempotencyKey: crypto.randomUUID() } }
      const generation = await generateAiVideo(unanswered.current.sent)
      unanswered.current = null
      if (!alive.current || current.current !== run) return generation
      const ids = takeIds(generation)
      const first = settledPhase(generation)
      claim(ids)
      if (first) unfinished.current.delete(generation.id)
      setTakes(ids.map((id) => ({
        id, phase: id === generation.id ? first ?? { kind: "working", generation } : { kind: "working", generation: null },
      })))
      if (first?.kind === "done") notifyCreditsSpent()
      ids.forEach((id) => { if (id !== generation.id || !first) void follow(id, run) })
      return generation
    } catch (err) {
      if (startLeftNothing(err, AI_VIDEO_START_REFUSALS)) unanswered.current = null
      if (isLimitError(err)) {
        setHead({ kind: "idle" })
        return null
      }
      const retryAt = rateLimitedUntil(err)
      if (retryAt !== undefined) {
        setHead({ kind: "failed", code: "rate_limited", retryAt })
        return null
      }
      const refused = refusal(err)
      if (refused) {
        setHead({ kind: "failed", code: refused.code, issue: refused.issue, replacement: refused.replacement, limit: videoStartLimits(err).limit })
        return null
      }
      reportClientError("start AI video generation", err)
      setHead({ kind: "failed", code: "start_failed" })
      return null
    }
  }, [follow, clearTimers, claim])

  /** Follow generations started elsewhere (before a reload, on another device, in the chat); false: none to follow. */
  const adopt = useCallback((generations: AiVideoGeneration[]): boolean => {
    const own = generations.filter((g) => settledPhase(g) === null && !followed.has(g.id))
    if (!own.length) return false
    const run = ++current.current
    clearTimers()
    claim(own.map((g) => g.id))
    setTakes(own.map((generation) => ({ id: generation.id, phase: { kind: "working", generation } })))
    own.forEach((g) => void follow(g.id, run))
    return true
  }, [follow, clearTimers, claim])

  /** Ask again about the takes still being made when the wait ran out (`id` alone when it is none of them). */
  const recheck = useCallback((id: string) => {
    const run = ++current.current
    clearTimers()
    const open = takes.filter((take) => take.phase.kind === "unknown" || take.phase.kind === "working").map((take) => take.id)
    const ids = open.length ? open : [id]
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
  return { catalogue, catalogueError, retryCatalogue, phase, takes, start, adopt, recheck, reset }
}

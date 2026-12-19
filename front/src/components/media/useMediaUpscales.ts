"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { useAuth } from "@/hooks/useAuth"
import { getAiVideoGeneration, type AiVideoGeneration, type AiVideoStatus } from "@/services/aiVideos"
import type { MediaAsset } from "@/services/mediaLibrary"
import { notifyCreditsSpent } from "@/services/usage"

import { aiVideoFailureText, isVideoChange } from "./aiVideoText"

/** A Recreate in 1080p or a Change video started on the Media page, shown as a tile until its new file lands. */
export interface PendingUpscale {
  /** The generation's id. */
  id: string
  /** The clip it recreates: its picture behind the tile's progress. */
  sourceUrl: string | null
  /** Where the new file lands: the tile shows in that folder and in All files. */
  folderId: string | null
  model: string
  expectedSeconds: number
  /** ms epoch: the tile's clock. */
  startedAt: number
  status: Exclude<AiVideoStatus, "succeeded">
  errorCode?: string | null
}

const POLL_MS = 4000
/** A row no poll settles in this long is dropped (a lost job: the pipeline's own sweep fails it). */
const GIVE_UP_MS = 60 * 60 * 1000
const storageKey = (userId: string) => `postory-media-upscales:${userId}`

function stored(raw: string | null): PendingUpscale[] {
  try {
    const value = JSON.parse(raw ?? "[]") as PendingUpscale[]
    return Array.isArray(value) ? value.filter((u) => u && typeof u.id === "string" && Date.now() - u.startedAt < GIVE_UP_MS) : []
  } catch {
    return []
  }
}

/**
 * The Media page's running 1080p copies: each a tile at the top of the grid with its progress, kept in this browser
 * so a reload or a return to the page picks them up again; polled until the file lands (then the grid reloads) or
 * fails (the tile says why until dismissed; nothing is charged).
 */
export function useMediaUpscales({ onLanded }: { onLanded: () => void }) {
  const intl = useIntl()
  const userId = useAuth().user?.id ?? null
  const [items, setItems] = useState<PendingUpscale[]>([])
  const latest = useRef(items)
  const loaded = useRef(false)
  useEffect(() => { latest.current = items }, [items])

  // Read after mount: localStorage during render is a hydration mismatch.
  useEffect(() => {
    if (!userId) return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setItems(stored(window.localStorage.getItem(storageKey(userId))))
  }, [userId])

  useEffect(() => {
    if (!userId || !loaded.current) return
    try {
      window.localStorage.setItem(storageKey(userId), JSON.stringify(items))
    } catch {
      // A full or blocked storage only loses the tiles on a reload.
    }
  }, [items, userId])
  // After the write above: the mount's empty list never overwrites what the read just took.
  useEffect(() => { if (userId) loaded.current = true }, [userId])

  const settle = useCallback((row: AiVideoGeneration) => {
    if (row.status === "succeeded") {
      setItems((prev) => prev.filter((u) => u.id !== row.id))
      notifyCreditsSpent()
      onLanded()
      toast.success(isVideoChange(row.model)
        ? intl.formatMessage({ id: "ai_video.change.done", defaultMessage: "The changed video is in Media." })
        : intl.formatMessage({ id: "ai_video.upscale.done", defaultMessage: "The 1080p video is in Media." }))
      return
    }
    if (row.status === "failed") toast.error(aiVideoFailureText(row.error_code ?? "", intl))
    setItems((prev) => prev.map((u) => (u.id === row.id ? { ...u, status: row.status as PendingUpscale["status"], errorCode: row.error_code } : u)))
  }, [intl, onLanded])

  const running = items.some((u) => u.status !== "failed")
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => {
      for (const u of latest.current) {
        if (u.status === "failed") continue
        getAiVideoGeneration(u.id).then((row) => {
          if (row.status !== u.status) settle(row)
        }, () => undefined) // a missed read: the next one
      }
    }, POLL_MS)
    return () => clearInterval(timer)
  }, [running, settle])

  /** A started copy: its tile now (an answer already made — a repeat of the same start — lands at once). */
  const add = useCallback((made: AiVideoGeneration, source: MediaAsset, folderId: string | null) => {
    if (made.status === "succeeded") {
      onLanded()
      return
    }
    const tile: PendingUpscale = {
      id: made.id,
      sourceUrl: source.url ?? null,
      folderId,
      model: made.model,
      expectedSeconds: made.expected_seconds || 60,
      startedAt: Date.now(),
      status: made.status,
      errorCode: made.error_code,
    }
    setItems((prev) => [tile, ...prev.filter((u) => u.id !== made.id)])
  }, [onLanded])

  const dismiss = useCallback((id: string) => setItems((prev) => prev.filter((u) => u.id !== id)), [])

  return { items, add, dismiss }
}

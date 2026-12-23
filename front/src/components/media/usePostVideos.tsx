"use client"

import { useCallback, useEffect, useState } from "react"
import { Loader2, VideoOff } from "lucide-react"
import { useIntl } from "react-intl"

import { reportClientError } from "@/lib/reportClientError"
import { getPostVideoGenerations, type AiVideoGeneration } from "@/services/aiVideos"

/** A board's cards mount together: one read answers them all. */
const SHARED_READ_MS = 3000
let shared: { at: number; read: Promise<AiVideoGeneration[]> } | null = null

/** Forget the page's read (tests). */
export const resetPostVideosRead = () => { shared = null }

function readPostVideos(): Promise<AiVideoGeneration[]> {
  if (!shared || Date.now() - shared.at > SHARED_READ_MS) {
    shared = { at: Date.now(), read: getPostVideoGenerations() }
  }
  return shared.read
}

/** What the post's control says while its window is closed: a video being made, or the last one not made. */
export type PostVideoStatus = "making" | "failed" | null

/**
 * A post part's Generate video window and the videos the server knows are still being made for that
 * part, whoever started them: read as the post shows and at each opening, so a reload, another page or another device
 * follows the clip that is already paid for. The window is mounted once opened or once there is one to follow, and
 * stays so while closed: the clip still lands on the post.
 */
export function usePostVideos(postId: string | null | undefined, segmentId: string | null = null) {
  const [open, setOpen] = useState(false)
  const [mounted, setMounted] = useState(false)
  const [status, setStatus] = useState<PostVideoStatus>(null)
  const [rows, setRows] = useState<AiVideoGeneration[]>([])

  useEffect(() => {
    if (!postId) return
    let live = true
    readPostVideos().then((all) => {
      if (!live) return
      // A part only the composer had when it was asked for (`target_unplaced`) can't be told apart after a reload.
      const own = all.filter((g) => g.post_id === postId && (g.segment_id ?? null) === segmentId && !g.target_unplaced)
      setRows(own)
      if (own.some((g) => g.status !== "succeeded")) setMounted(true)
    }).catch((err) => reportClientError("read the post's AI videos", err))
    return () => { live = false }
  }, [postId, segmentId, open])

  const show = useCallback(() => {
    setMounted(true)
    setOpen(true)
  }, [])

  return { mounted, status, show, window: { open, onOpenChange: setOpen, postVideos: rows, onStatus: setStatus } }
}

/** The status as the post's control shows it: its icon and its words (`className` theirs). */
export function PostVideoStatusLabel({ status, className }: { status: NonNullable<PostVideoStatus>; className?: string }) {
  const { formatMessage } = useIntl()
  return status === "making" ? (
    <>
      <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
      <span className={className}>{formatMessage({ id: "ai_video.post_making", defaultMessage: "Making video…" })}</span>
    </>
  ) : (
    <>
      <VideoOff className="size-4 text-destructive" aria-hidden />
      <span className={className}>{formatMessage({ id: "ai_video.post_failed", defaultMessage: "Video failed" })}</span>
    </>
  )
}

import { useCallback, useEffect, useSyncExternalStore } from "react"
import type { PostMedia } from "@/types/post"

export interface MediaSize {
  width: number
  height: number
}

/**
 * Each item's displayed size, read once per URL in the browser where its row
 * records none (an older upload; a video whose moov the backend could not
 * read): Instagram's feed refuses a photo outside 4:5–1.91:1, and every post's
 * media lays out by its shape (`media/mediaLayout`). Shared by the cards, the
 * previews and the composer's problem list, so one load serves all.
 */
const measured = new Map<string, MediaSize>()
const pending = new Set<string>()
const listeners = new Set<() => void>()
let version = 0

function settle(url: string, width: number, height: number) {
  pending.delete(url)
  if (!width || !height) return
  measured.set(url, { width, height })
  version += 1
  listeners.forEach((listener) => listener())
}

function measureImage(url: string) {
  const image = new Image()
  image.onload = () => settle(url, image.naturalWidth, image.naturalHeight)
  image.onerror = () => { pending.delete(url) }
  image.src = url
}

/** A video's size from its metadata alone; the element lets the file go once read. */
function measureVideo(url: string) {
  const video = document.createElement("video")
  const release = () => {
    video.removeAttribute("src")
    video.load()
  }
  video.preload = "metadata"
  video.muted = true
  video.onloadedmetadata = () => {
    settle(url, video.videoWidth, video.videoHeight)
    release()
  }
  video.onerror = () => {
    pending.delete(url)
    release()
  }
  video.src = url
}

function measure(url: string, kind: PostMedia["mediaType"]) {
  // An audio file has no picture to measure: it takes its placeholder's shape.
  if (kind === "audio") return
  if (measured.has(url) || pending.has(url) || typeof window === "undefined") return
  if (kind === "image" ? typeof Image === "undefined" : typeof document === "undefined") return
  pending.add(url)
  if (kind === "image") measureImage(url)
  else measureVideo(url)
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

/** A media item's size: the one its row carries, else the browser's read of it. */
export function mediaSize(item: PostMedia): MediaSize | null {
  if (item.width && item.height) return { width: item.width, height: item.height }
  return measured.get(item.publicUrl) ?? null
}

/** `mediaSize` for `media`, re-rendering once an item's size is read. */
export function useMediaSizes(media: readonly PostMedia[]): (item: PostMedia) => MediaSize | null {
  const seen = useSyncExternalStore(subscribe, () => version, () => 0)
  const wanted = media
    .filter((item) => item.status !== "removed" && !(item.width && item.height) && item.publicUrl)
    .map((item) => `${item.mediaType}\t${item.publicUrl}`)
    .join("\n")
  useEffect(() => {
    if (!wanted) return
    for (const line of wanted.split("\n")) {
      const [kind, url] = line.split("\t")
      measure(url, kind as PostMedia["mediaType"])
    }
  }, [wanted])
  // A new function when a size lands, so a memo over it recomputes.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useCallback((item: PostMedia) => mediaSize(item), [seen])
}

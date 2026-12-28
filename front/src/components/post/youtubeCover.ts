"use client"

import { useEffect, useState } from "react"
import { mediaRules } from "@/lib/networkLimits"
import { getLibraryAsset, type MediaAsset } from "@/services/mediaLibrary"

/**
 * A video's cover is the account's `thumbnail_media_id` setting: one of the
 * user's library files (a YouTube video's; an Instagram reel's;
 * a video's on Pinterest, Facebook, LinkedIn, Telegram, Mastodon), never the post's shared media, so no other network gets it. The
 * settings hold only its id; its picture is read here once per id and shared by
 * the settings panel and every preview card.
 */

/** The JPEG and PNG YouTube takes as a cover (`thumbnails.set`, the backend's `YouTubeProvider.media`). */
export const COVER_MIMES = ["image/jpeg", "image/png"] as const

/** A network that takes any image takes these as a cover. */
const STILL_IMAGES = ["image/jpeg", "image/png", "image/webp"]

/** The image types `platform` takes as a cover: its own cover types, else its images', never a GIF (the backend's `cover_file.cover_mimes`). */
export function coverMimes(platform: string): readonly string[] {
  const rules = mediaRules(platform)
  if (!rules) return COVER_MIMES
  return (rules.cover_mimes ?? rules.image_mimes ?? STILL_IMAGES).filter((mime) => mime !== "image/gif")
}

/** The settings field that holds the cover (its schema widget is `cover`). */
export const COVER_FIELD = "thumbnail_media_id"

export interface CoverFile {
  id: string
  url: string
  name: string
}

const known = new Map<string, Promise<CoverFile | null>>()

/** A file just uploaded or picked: the panel and the previews show it at once. */
export function rememberCover(asset: Pick<MediaAsset, "id" | "url" | "file_name">): CoverFile {
  const file = { id: asset.id, url: asset.url, name: asset.file_name }
  known.set(asset.id, Promise.resolve(file))
  return file
}

function readCover(id: string): Promise<CoverFile | null> {
  let read = known.get(id)
  if (!read) {
    // Another user's file, a deleted one or none answers 404: no picture (the preflight names the problem).
    read = getLibraryAsset(id).then((asset) => ({ id, url: asset.url, name: asset.file_name }), () => null)
    known.set(id, read)
  }
  return read
}

/** The cover the setting names: undefined while it is read, null when none or gone. */
export function useCoverFile(id: unknown): CoverFile | null | undefined {
  const wanted = typeof id === "string" && id ? id : null
  const [file, setFile] = useState<{ id: string; file: CoverFile | null } | null>(null)
  useEffect(() => {
    if (!wanted) return
    let live = true
    void readCover(wanted).then((found) => { if (live) setFile({ id: wanted, file: found }) })
    return () => { live = false }
  }, [wanted])
  if (!wanted) return null
  return file?.id === wanted ? file.file : undefined
}

"use client"

import { useAccessState } from "@/hooks/useAccessState"
import { useState, type ReactNode } from "react"
import dynamic from "next/dynamic"
import { useRouter } from "next/navigation"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { apiErrorText } from "@/lib/apiErrorText"
import { reportClientError } from "@/lib/reportClientError"
import { ApiError } from "@/services/api"
import { saveChatPhotoToLibrary } from "@/services/chatAttachments"
import { getLibraryAsset, type MediaAsset } from "@/services/mediaLibrary"
import type { Element, ElementCategory } from "@/types/elements"
import type { MediaKind } from "@/types/post"

import type { ElementSource } from "./elementSaved"
import type { ConnectorVoice } from "./voiceStart"

// Loaded on first use: the dialog's form picks files from Media, and Media's own dialog
// offers "Add as element" through this hook — an eager import would close that loop.
const AddAsElementDialog = dynamic(() => import("./AddAsElementDialog").then((m) => m.AddAsElementDialog))

/** A file to make an element of: a chat photo or video (saved to Media first, as "Save to library" does), a Media
 *  file, or a Media file by its id (a connector's file the chat saved, its `media_saved` card). */
export type AddAsElementTarget = ({ chatPhotoId: string } | { asset: MediaAsset } | { assetId: string }) & {
  /** The connector voice an audio was spoken in: a new voice Element starts with it named. */
  voice?: ConnectorVoice | null
  /** A new element starts on this category (a Create character / location sheet's Save as …). */
  category?: ElementCategory | null
}

/**
 * "Add as element" anywhere a photo or video is: `start` puts the file in Media when it
 * is a chat's, then opens the dialog; `dialog` goes in the host's tree; `busy` while the file is saved.
 */
export function useAddAsElement(source: ElementSource, onSaved?: (item: Element) => void): {
  start: (target: AddAsElementTarget) => Promise<void>
  busy: boolean
  dialog: ReactNode
} {
  const { planFirst } = useAccessState()
  const intl = useIntl()
  const router = useRouter()
  const [asset, setAsset] = useState<MediaAsset | null>(null)
  const [voice, setVoice] = useState<ConnectorVoice | null>(null)
  const [category, setCategory] = useState<ElementCategory | null>(null)
  const [busy, setBusy] = useState(false)

  const start = async (target: AddAsElementTarget) => {
    if (planFirst()) return
    setVoice(target.voice ?? null)
    setCategory(target.category ?? null)
    if ("asset" in target) {
      setAsset(target.asset)
      return
    }
    setBusy(true)
    try {
      if ("assetId" in target) {
        const detail = await getLibraryAsset(target.assetId)
        setAsset({ ...detail, media_type: detail.media_type as MediaKind })
      } else {
        setAsset(await saveChatPhotoToLibrary(target.chatPhotoId))
      }
    } catch (err) {
      const openLibrary = {
        label: intl.formatMessage({ id: "chat.attach.open_library", defaultMessage: "Open library" }),
        onClick: () => router.push("/media-library"),
      }
      if (err instanceof ApiError && err.code === "media_library_full") {
        toast.error(intl.formatMessage({ id: "chat.attach.library_full", defaultMessage: "Your media library is full" }), {
          description: intl.formatMessage({ id: "elements.add_as.library_full_hint", defaultMessage: "An element’s files live in your library. Free up space or get more, then try again." }),
          action: openLibrary,
        })
      } else {
        reportClientError("Add as element: saving the chat file failed:", err)
        toast.error(intl.formatMessage({ id: "elements.add_as.save_failed", defaultMessage: "Couldn’t prepare the file. Try again." }), {
          description: apiErrorText(err, intl),
        })
      }
    } finally {
      setBusy(false)
    }
  }

  return {
    start,
    busy,
    dialog: <AddAsElementDialog asset={asset} voice={voice} category={category} onSaved={onSaved} onOpenChange={(open) => { if (!open) setAsset(null) }} source={source} />,
  }
}

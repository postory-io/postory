"use client"

import dynamic from "next/dynamic"
import { usePlanGate } from "@/components/billing/plans/usePlanGate"
import { useAccessState } from "@/hooks/useAccessState"
import { useCallback, useState, type ReactNode } from "react"
import { useIntl } from "react-intl"

import { MAX_CHAT_PHOTOS } from "@/components/chat/attachments/chatPhotoRefusal"
import type { LibraryPick } from "@/components/chat/attachments/useChatAttachments"
import type { CreateInChatRequest } from "@/components/create/useCreateInChat"
import { getAiVideoGeneration } from "@/services/aiVideos"
import type { BackdropResult } from "@/services/backdrops"
import type { MediaAsset } from "@/services/mediaLibrary"

import { retiredVideoModel } from "./aiVideoText"
import { choiceFor } from "./useAiVideoForm"
import { useAiVideoGeneration } from "./useAiVideoGeneration"
import { useBackdropWindow } from "./backdrop/useBackdropWindow"
import type { MediaAiHandlers } from "./MediaAiActions"
import { UpscaleVideoDialog } from "./UpscaleVideoDialog"
import { useMediaUpscales } from "./useMediaUpscales"
import { promptWithSkills, type MediaAiDetail } from "./mediaAiEdit"

/** Lazy: the window holds the chat composer, whose From library picker is the Media library itself (an import cycle). */
const CreateInChatDialog = dynamic(() => import("@/components/create/CreateInChatDialog").then((m) => m.CreateInChatDialog), { ssr: false })

/** A library file as the chat composer's From library pick. */
const pickOf = (asset: MediaAsset): LibraryPick => ({
  id: asset.id, file_name: asset.file_name, url: asset.url, media_type: asset.media_type, duration_seconds: asset.duration_seconds ?? null,
})

/**
 * The Media page's AI actions ("…"): Generate image
 * and Generate video, and a file's Edit with AI, Make a video from it, a made video's Edit, Make one like it and
 * Change open the Create image / Create video window (`CreateInChatDialog`) — the files attached, the words and
 * settings that fit put in — whose Send starts a normal chat on this tab. Recreate in 1080p stays its own window:
 * one button, no words. Every result is a new library file; the original is never touched.
 */
export function useMediaAiWindows({ enabled, onGenerated, onFramed }: {
  enabled: boolean
  onGenerated: () => void
  /** An image put on a background (or its original, taken off one). */
  onFramed: (image: BackdropResult) => void
}) {
  const { formatMessage } = useIntl()
  const { catalogue } = useAiVideoGeneration(enabled)
  const [request, setRequest] = useState<CreateInChatRequest | null>(null)
  const [upscaling, setUpscaling] = useState<MediaAsset | null>(null)
  const [upscaleOpen, setUpscaleOpen] = useState(false)
  const { openUpgrade } = usePlanGate()
  const { planFirst } = useAccessState()

  // By code, not AI, yet the same kind of act: a new file from this one.
  const backdrop = useBackdropWindow("media", onFramed)

  // A started 1080p copy: a tile at the top of the grid until its file lands (or fails, nothing charged).
  const upscales = useMediaUpscales({ onLanded: onGenerated })

  // The empty window opens to look at; one with a file attached works on that file, which needs a plan.
  const open = useCallback((next: Omit<CreateInChatRequest, "from">) => {
    if (next.picks?.length && planFirst()) return
    setRequest({ ...next, from: "media" })
  }, [planFirst])

  /** Generate image: the selected files attached (a message's room). */
  const generateImage = useCallback((selected: MediaAsset[]) => {
    open({ kind: "image", action: "create", picks: selected.slice(0, MAX_CHAT_PHOTOS).map(pickOf) })
  }, [open])

  /** Generate video: the selected files attached; the agent reads their roles from the words. */
  const generateVideo = useCallback((selected: MediaAsset[]) => {
    open({ kind: "video", action: "create", picks: selected.slice(0, MAX_CHAT_PHOTOS).map(pickOf) })
  }, [open])

  const handlers: Omit<MediaAiHandlers, "editVideo"> & { editVideo: (asset: MediaAsset, made: MediaAiDetail) => void } = {
    putOnBackground: (asset) => backdrop.start({ imageId: asset.id, url: asset.url, width: asset.width, height: asset.height }),
    editImage: (asset) => open({
      kind: "image", action: "edit", picks: [pickOf(asset)], editPick: true,
      text: formatMessage({ id: "create_in_chat.text_edit_image", defaultMessage: "Change this image: " }),
    }),
    animate: (asset) => open({
      kind: "video", action: "make_video", picks: [pickOf(asset)],
      text: formatMessage({ id: "create_in_chat.text_animate", defaultMessage: "Make a video from this photo: " }),
    }),
    editVideo: (asset, made) => {
      // The user's own words (and the skills they picked) back in the box, its model and settings in the pill.
      const skills = made.generation_id ? getAiVideoGeneration(made.generation_id).then((g) => g.skills ?? [], () => []) : Promise.resolve([])
      void skills.then((picked) => {
        const wanted = {
          ...(made.aspect ? { aspect: made.aspect } : {}),
          ...(made.duration_s ? { duration: made.duration_s } : {}),
          ...(made.resolution ? { resolution: made.resolution } : {}),
          ...(made.sound != null ? { sound: made.sound } : {}),
        }
        // A retired model goes to the pill as it was: the pill sets its replacement and says so (QA
        // 12-10: handing over the replacement itself switched it with no word).
        const retired = retiredVideoModel(made.model_id, catalogue ?? undefined)
        const modelId = retired ? made.model_id : made.current_model_id ?? made.model_id
        const model = catalogue?.models.find((m) => m.id === modelId) ?? null
        const choice = model ? choiceFor(model, wanted) : null
        open({
          kind: "video", action: "edit", picks: [pickOf(asset)],
          text: promptWithSkills(made.prompt ?? "", picked),
          video: retired && made.model_id
            ? { model: made.model_id, choice: { aspect: "", duration: 0, resolution: "", sound: false, ...wanted } }
            : model && choice ? { model: model.id, choice } : null,
        })
      })
    },
    upscale: (asset) => {
      if (openUpgrade("video_editing")) return
      setUpscaling(asset)
      setUpscaleOpen(true)
    },
    change: (asset) => {
      if (openUpgrade("video_editing")) return
      open({
        kind: "video", action: "change_video", picks: [pickOf(asset)],
        text: formatMessage({ id: "create_in_chat.text_change_video", defaultMessage: "Change this video: " }),
        videoChange: { seconds: asset.duration_seconds ?? null },
      })
    },
    likeVideo: (asset) => open({
      kind: "video", action: "like_this", picks: [pickOf(asset)],
      text: formatMessage({ id: "create_in_chat.text_like_video", defaultMessage: "Make a video like this one: " }),
    }),
    // The next part of one video: the clip attached, its own model kept, so the parts join by copy.
    continueVideo: (asset) => {
      const model = catalogue?.models.find((x) => x.id === asset.ai?.model_id) ?? null
      const short = asset.width && asset.height ? Math.min(asset.width, asset.height) : 0
      const resolution = [480, 720, 1080].find((r) => Math.abs(r - short) <= 40)
      const choice = model ? choiceFor(model, {
        ...(asset.width && asset.height ? { aspect: asset.width < asset.height ? "9:16" : asset.width > asset.height ? "16:9" : "1:1" } : {}),
        ...(resolution ? { resolution: `${resolution}p` } : {}),
      }) : null
      open({
        kind: "video", action: "continue", picks: [pickOf(asset)],
        text: formatMessage({ id: "create_in_chat.text_continue_video", defaultMessage: "Continue this video: " }),
        video: model && choice ? { model: model.id, choice } : null,
      })
    },
  }

  const dialogs: ReactNode = (
    <>
      {backdrop.dialog}
      <CreateInChatDialog request={request} onOpenChange={(next) => { if (!next) setRequest(null) }} />
      {upscaling && (
        <UpscaleVideoDialog
          key={upscaling.id}
          open={upscaleOpen}
          onOpenChange={setUpscaleOpen}
          video={{ kind: "library", id: upscaling.id }}
          previewUrl={upscaling.url}
          folderId={upscaling.folder_id ?? null}
          onStarted={(made) => upscales.add(made, upscaling, upscaling.folder_id ?? null)}
        />
      )}
    </>
  )

  return { handlers, generateImage, generateVideo, dialogs, upscales }
}

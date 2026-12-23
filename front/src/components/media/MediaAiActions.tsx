"use client"

import { FastForward, Frame, Pencil, Brush } from "lucide-react"
import { useIntl } from "react-intl"

import { RiImageAiLine, RiVideoAiLine, RiHdLine } from "@/components/ui/reactIconsSubset"
import type { MediaAsset } from "@/services/mediaLibrary"

import { canUpscale, isVideoChange, isVideoEdit, isVideoUpscale } from "./aiVideoText"
import { ViewerMenuItem } from "./MediaViewer"

/** What the Media page's AI windows do with one library file. */
export interface MediaAiHandlers {
  /** An image into Generate image as the photo to change; the result is a new file. */
  editImage: (asset: MediaAsset) => void
  /** An image put on a background: a new file beside it, by code (no AI, no credits). */
  putOnBackground?: (asset: MediaAsset) => void
  /** An image as a new video's start photo. */
  animate: (asset: MediaAsset) => void
  /** A made video: its window again with what made it (and the clip as the reference where the model takes one). */
  editVideo: (asset: MediaAsset) => void
  /** Any video as a new one's reference ("make one like it"). */
  likeVideo: (asset: MediaAsset) => void
  /** A video below 1080p recreated in 1080p: a new library file, this one kept. */
  upscale?: (asset: MediaAsset) => void
  /** Any video with something in it changed: a new library file, this one kept. */
  change?: (asset: MediaAsset) => void
  /** A made video carried on from its end: the next part of one video, its model and shape kept. */
  continueVideo?: (asset: MediaAsset) => void
}

/**
 * The Media viewer's AI actions on one file, as items of its ⋯ menu (one main button, the rest in ⋯):
 * an image — Put on a background, Change this image, Make a video from it; a made video — Edit (what made it, back in the
 * video window), Continue video; any video — Recreate in 1080p (below 1080p) and Change; an uploaded video — Make one
 * like it (a reference-capable model follows it). `referenceRefusal`: why the video can't be a reference.
 */
export function MediaAiMenuItems({ asset, ai, handlers, referenceRefusal }: {
  asset: MediaAsset
  /** Made by AI, with its record loaded (a video's Edit needs it). */
  ai: { made: boolean; ready: boolean }
  handlers: MediaAiHandlers
  referenceRefusal: string | null
}) {
  const intl = useIntl()
  const t = (id: string, defaultMessage: string) => intl.formatMessage({ id, defaultMessage })
  if (asset.media_type === "image") {
    return (
      <>
        {handlers.putOnBackground && (
          <ViewerMenuItem testId="media-put-on-background" icon={<Frame aria-hidden />} onSelect={() => handlers.putOnBackground?.(asset)}
            label={t("backdrop.action", "Put on a background")} />
        )}
        <ViewerMenuItem testId="media-ai-edit-image" icon={<RiImageAiLine aria-hidden />} onSelect={() => handlers.editImage(asset)}
          label={t("media_edit.edit_image", "Change this image")} />
        <ViewerMenuItem testId="media-ai-animate" icon={<RiVideoAiLine aria-hidden />} onSelect={() => handlers.animate(asset)}
          label={t("media_edit.animate", "Make a video from it")} />
      </>
    )
  }
  if (asset.media_type !== "video") return null
  const model = asset.ai?.model_id
  // An edit, a 1080p copy or a change has no model to carry it on.
  const continues = !!handlers.continueVideo && ai.made && !!model && !isVideoEdit(model) && !isVideoUpscale(model) && !isVideoChange(model)
  return (
    <>
      {ai.made ? (
        <ViewerMenuItem testId="media-preview-edit-video" icon={<Pencil aria-hidden />} disabled={!ai.ready}
          onSelect={() => handlers.editVideo(asset)} label={t("media_edit.edit", "Edit")} />
      ) : (
        <ViewerMenuItem testId="media-preview-like-video" icon={<RiVideoAiLine aria-hidden />} disabled={!!referenceRefusal}
          note={referenceRefusal} onSelect={() => handlers.likeVideo(asset)} label={t("media_edit.like_video", "Make one like it")} />
      )}
      {handlers.change && (
        <ViewerMenuItem testId="media-preview-change" icon={<Brush aria-hidden />} onSelect={() => handlers.change?.(asset)}
          label={t("ai_video.change.action", "Change")} />
      )}
      {continues && (
        <ViewerMenuItem testId="media-preview-continue" icon={<FastForward aria-hidden />} onSelect={() => handlers.continueVideo?.(asset)}
          label={t("ai_video.continue.action", "Continue video")} />
      )}
      {handlers.upscale && canUpscale(asset.width, asset.height, model) && (
        <ViewerMenuItem testId="media-preview-upscale" icon={<RiHdLine aria-hidden />} onSelect={() => handlers.upscale?.(asset)}
          label={t("ai_video.upscale.title", "Recreate in 1080p")} />
      )}
    </>
  )
}

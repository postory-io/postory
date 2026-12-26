"use client"

import Link from "next/link"
import { useCallback, useEffect, useState, type ReactNode } from "react"
import { useIntl, type IntlShape } from "react-intl"

import { CATEGORY_ICON, categoryCopy } from "@/components/elements/elementCategories"
import { ELEMENTS_SETTINGS_PATH } from "@/components/elements/elementText"
import { Button } from "@/components/ui/button"
import { formatDuration } from "@/components/post/media/mediaLayout"
import { apiErrorText } from "@/lib/apiErrorText"
import { audioFormatNames } from "@/lib/mediaTypes"
import { getLibraryAsset, type MediaAsset, type MediaAssetDetail } from "@/services/mediaLibrary"

import { aiVideoAspectLabel } from "./aiVideoText"
import { sourceLabel } from "./LibraryFilters"
import { MediaAiInputs } from "./MediaAiInputs"
import { PostRow } from "./MediaTileChip"
import { formatBytes } from "./useMediaLibrary"
import { ViewerFacts, ViewerPrompt, ViewerRow, ViewerSection } from "./viewerParts"

type DetailState =
  | { id: string; status: "ready"; detail: MediaAssetDetail }
  | { id: string; status: "error"; text: string }

/** The file's full record (its folder, every post, the AI prompt), loaded when its preview opens. */
export function useMediaAssetDetail(assetId: string | null) {
  const intl = useIntl()
  const [state, setState] = useState<DetailState | null>(null)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!assetId) return
    let live = true
    getLibraryAsset(assetId).then(
      (detail) => { if (live) setState({ id: assetId, status: "ready", detail }) },
      (err: unknown) => {
        if (!live) return
        setState({ id: assetId, status: "error", text: apiErrorText(err, intl) || intl.formatMessage({ id: "media_library.info_failed", defaultMessage: "Couldn't load this file's details." }) })
        console.error("Media file details failed", err)
      },
    )
    return () => { live = false }
  }, [assetId, attempt, intl])
  // Another file's state reads as loading (null); a retry clears the error first.
  const retry = useCallback(() => { setState(null); setAttempt((n) => n + 1) }, [])
  return { state: state && state.id === assetId ? state : null, retry }
}

/** The cleanup's date ("Feb 21, 2027"); "Soon" once past or under an hour away. */
function deleteDate(intl: IntlShape, iso: string): string {
  const when = new Date(iso)
  return when.getTime() - Date.now() < 60 * 60 * 1000
    ? intl.formatMessage({ id: "media_library.info_deletes_soon", defaultMessage: "Soon" })
    : intl.formatDate(when, { dateStyle: "medium" })
}

function Pending() {
  return <span aria-hidden className="block h-4 w-24 animate-pulse rounded bg-muted" />
}

/**
 * Everything about one library file, beside its picture: type, size, dimensions, when it was
 * added, how it arrived (an AI image: its model and prompt), its folder, the cleanup date,
 * the elements holding it (each a link to it), every post it is on, then `children` (the alt editor). What the list
 * already carries shows at once; the folder, prompt, elements and posts come from the file's own record.
 */
export function MediaPreviewInfo({ asset, children, loaded }: {
  asset: MediaAsset
  children?: ReactNode
  /** The file's record when its opener already reads it (`useMediaAssetDetail`). */
  loaded?: ReturnType<typeof useMediaAssetDetail>
}) {
  const intl = useIntl()
  const own = useMediaAssetDetail(loaded ? null : asset.id)
  const { state, retry } = loaded ?? own
  const detail = state?.status === "ready" ? state.detail : null
  const pending = state === null
  const ai = asset.source === "ai" || !!asset.ai
  const model = detail?.ai?.model_name ?? asset.ai?.model_name ?? null
  // "Image · JPEG": the kind and the format.
  // An audio type by the name people know it by ("audio/mpeg" is MP3).
  const format = asset.media_type === "audio"
    ? audioFormatNames([asset.mime_type])[0]
    : asset.mime_type.split("/")[1]?.replace(/^x-/, "").toUpperCase()
  const kindText = intl.formatMessage({ id: "media_library.info_kind", defaultMessage: "{kind, select, video {Video} audio {Audio} other {Image}}" }, { kind: asset.media_type })
  const kind = format ? `${kindText} · ${format}` : kindText
  return (
    <section className="flex min-w-0 flex-col gap-4" data-testid="media-preview-info"
      aria-label={intl.formatMessage({ id: "media_library.info_title", defaultMessage: "File details" })}>
      {ai && detail?.ai?.prompt && (
        <ViewerPrompt text={detail.ai.prompt} testId="media-preview-prompt"
          label={intl.formatMessage({ id: "media_library.info_prompt", defaultMessage: "Prompt" })} />
      )}
      <ViewerFacts>
        <ViewerRow label={intl.formatMessage({ id: "media_library.info_type_label", defaultMessage: "Type" })}>{kind}</ViewerRow>
        {asset.width && asset.height ? (
          <ViewerRow label={intl.formatMessage({ id: "media_library.info_dimensions", defaultMessage: "Dimensions" })}>
            <bdi dir="ltr">{intl.formatMessage({ id: "media_library.info_dimensions_value", defaultMessage: "{width} × {height}" }, { width: asset.width, height: asset.height })}</bdi>
          </ViewerRow>
        ) : null}
        {asset.media_type !== "image" && asset.duration_seconds ? (
          <ViewerRow label={intl.formatMessage({ id: "media_library.info_duration", defaultMessage: "Duration" })}>{formatDuration(Math.floor(asset.duration_seconds))}</ViewerRow>
        ) : null}
        <ViewerRow label={intl.formatMessage({ id: "media_library.info_size", defaultMessage: "Size" })}><bdi dir="ltr">{formatBytes(intl, asset.file_size)}</bdi></ViewerRow>
        <ViewerRow label={intl.formatMessage({ id: "media_library.info_added", defaultMessage: "Added" })}>
          {intl.formatDate(asset.created_at, { dateStyle: "medium", timeStyle: "short" })}
        </ViewerRow>
        <ViewerRow label={intl.formatMessage({ id: "media_library.filter_source", defaultMessage: "Source" })} testId="media-preview-source">
          {sourceLabel(intl, ai ? "ai" : asset.source ?? "upload")}
        </ViewerRow>
        {/* No model on record (a file joined from parts): no row, never a dash. */}
        {ai && (model || pending) && (
          <ViewerRow label={intl.formatMessage({ id: "media_library.info_model", defaultMessage: "Model" })} testId="media-preview-model">
            {model ?? <Pending />}
          </ViewerRow>
        )}
        {detail?.ai?.kind === "video" && detail.ai.duration_s && detail.ai.aspect && (
          <ViewerRow label={intl.formatMessage({ id: "media_edit.settings", defaultMessage: "Settings" })} testId="media-preview-ai-settings">
            {[
              intl.formatMessage({ id: "ai_video.chat.seconds", defaultMessage: "{n} s" }, { n: detail.ai.duration_s }),
              aiVideoAspectLabel(detail.ai.aspect, intl),
              detail.ai.resolution,
            ].filter(Boolean).join(" · ")}
          </ViewerRow>
        )}
        {detail?.ai?.inputs?.length ? (
          <ViewerRow label={intl.formatMessage({ id: "media_edit.made_from", defaultMessage: "Made from" })} testId="media-preview-inputs">
            <MediaAiInputs inputs={detail.ai.inputs} testId="media-preview-input-list" />
          </ViewerRow>
        ) : null}
        <ViewerRow label={intl.formatMessage({ id: "media_library.info_folder", defaultMessage: "Folder" })} testId="media-preview-folder">
          {detail ? (detail.folder?.name ?? intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" }))
            : !asset.folder_id ? intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })
            : pending ? <Pending /> : "—"}
        </ViewerRow>
        <ViewerRow label={intl.formatMessage({ id: "media_library.info_auto_delete", defaultMessage: "Auto-delete" })} testId="media-preview-deletes">
          {asset.auto_delete_at
            ? deleteDate(intl, asset.auto_delete_at)
            : intl.formatMessage({ id: "media_library.info_kept", defaultMessage: "Kept until you delete it" })}
        </ViewerRow>
      </ViewerFacts>
      {detail?.elements?.length ? (
        <ViewerSection testId="media-preview-elements"
          title={intl.formatMessage({ id: "media_library.info_elements", defaultMessage: "Elements" })}>
          <div className="-mx-2 flex flex-col">
            {detail.elements.map((element) => {
              const Icon = CATEGORY_ICON[element.category]
              return (
                <Link key={element.id} href={`${ELEMENTS_SETTINGS_PATH}?edit=${element.id}`}
                  data-testid="media-preview-element-link"
                  className="flex min-w-0 items-center gap-2.5 rounded-lg px-2 py-1.5 pointer-coarse:py-2.5 outline-none hover:bg-muted focus-visible:bg-muted">
                  <span aria-hidden className="flex size-7 shrink-0 items-center justify-center rounded-full bg-muted text-dim">
                    <Icon className="size-3.5" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] leading-5">{element.name}</span>
                    <span className="block truncate text-xs text-dim">{categoryCopy(intl, element.category).label}</span>
                  </span>
                </Link>
              )
            })}
          </div>
        </ViewerSection>
      ) : null}
      <ViewerSection testId="media-preview-posts" title={<>
        {intl.formatMessage({ id: "media_library.info_used_in", defaultMessage: "Used in" })}
        {detail && detail.posts.length > 0 && <span className="ml-1.5 font-normal text-dim tabular-nums">{intl.formatNumber(detail.posts.length)}</span>}
      </>}>
        {state?.status === "error" ? (
          <div role="alert" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-danger">
            <span>{state.text}</span>
            <Button type="button" variant="outline" size="sm" onClick={retry}>
              {intl.formatMessage({ id: "media_library.retry", defaultMessage: "Try again" })}
            </Button>
          </div>
        ) : !detail ? (
          <div aria-hidden className="flex flex-col gap-2" data-testid="media-preview-posts-loading">
            {[0, 1].map((i) => (
              <div key={i} className="flex items-center gap-2.5 px-2 py-1.5">
                <span className="size-7 shrink-0 animate-pulse rounded-full bg-muted" />
                <span className="flex flex-1 flex-col gap-1.5"><Pending /><span className="block h-3 w-16 animate-pulse rounded bg-muted" /></span>
              </div>
            ))}
          </div>
        ) : detail.posts.length === 0 ? (
          <p className="text-sm text-dim">{intl.formatMessage({ id: "media_library.info_no_posts", defaultMessage: "Not used in any post yet" })}</p>
        ) : (
          <div className="-mx-2 flex flex-col">
            {detail.posts.map((post) => <PostRow key={post.id} post={post} />)}
          </div>
        )}
      </ViewerSection>
      {children}
    </section>
  )
}

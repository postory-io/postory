"use client"

import { VideoPlayer } from "@/components/ui/video-player"
import Link from "next/link"
import { createContext, useContext, useEffect, useState, type ReactNode } from "react"
import { IntlContext, useIntl } from "react-intl"
import { toast } from "sonner"
import { Download, ExternalLink, Images, LinkIcon, Loader2 } from "lucide-react"
import { chatFileName } from "@/components/chat/attachments/chatPhotoLabel"
import { useAddAsElement } from "@/components/elements/useAddAsElement"
import { ElementsIcon } from "@/components/layout/app-nav"
import { AudioRow } from "@/components/media/audio"
import { Hint } from "@/components/ui/tooltip"
import { apiErrorText } from "@/lib/apiErrorText"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"
import type { MediaRefItem, MediaRefSaved } from "@/services/sessionMediaRefs"
import { mediaKindOf } from "./chatMediaPolicy"
import type { MediaRefResolver } from "./mediaRefResolver"

/**
 * A file the chat may show and play on its own: a reply's media ref resolved to the user's own
 * connector result or library file (`mediaRefResolver.ts`), or a direct file link the user pasted in their
 * own message. Neither URL is one the model composed, so neither reopens's channel.
 */

/** The chat's resolver (the owner's chat only: `ChatSessionView`); without it a ref reads "Media unavailable". */
export const MediaRefContext = createContext<MediaRefResolver | null>(null)

type FileKind = MediaRefItem["kind"]

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "")
  } catch {
    return ""
  }
}

function fileNameOf(url: string): string | undefined {
  try {
    return decodeURIComponent(new URL(url).pathname.split("/").pop() || "") || undefined
  } catch {
    return undefined
  }
}

/** A first-frame poster for a video with none: the browser seeks to 0.1 s on its metadata. */
function withPosterFrame(url: string): string {
  return url.includes("#") ? url : `${url}#t=0.1`
}

const LINK = "text-xs text-muted-foreground no-underline hover:text-foreground"

/** The file's link: its name and host, opening in a new tab. */
function FileLink({ url, name, host, chip = false }: { url: string; name?: string | null; host: string; chip?: boolean }) {
  const label = [name?.trim(), host].filter(Boolean).join(" · ")
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer nofollow"
      data-testid="chat-file-link"
      className={cn(
        LINK,
        "inline-flex max-w-full items-center gap-1.5 align-middle",
        chip && "my-1 rounded-md border border-border bg-muted/40 px-2 py-1",
      )}
    >
      {chip ? <LinkIcon className="size-3.5 shrink-0" aria-hidden /> : <ExternalLink className="size-3 shrink-0" aria-hidden />}
      <span className="truncate">{label || url}</span>
    </a>
  )
}

/** An audio row's end: a library file opens in Media, any other file at its own link. */
function AudioAction({ url, inLibrary }: { url: string; inLibrary: boolean }) {
  const intl = useContext(IntlContext)
  const text = (id: string, defaultMessage: string) => (intl ? intl.formatMessage({ id, defaultMessage }) : defaultMessage)
  const look = "text-xs text-dim no-underline hover:text-ink"
  return inLibrary ? (
    <Link href="/media-library" className={look}>{text("studio.saved_media.open", "Open in Media")}</Link>
  ) : (
    <a href={url} target="_blank" rel="noopener noreferrer nofollow" data-testid="chat-file-link" className={look}>
      {text("chat.media.open_link", "Open link")}
    </a>
  )
}

/**
 * One file shown as its picture or player with its name · host link under it, an audio as the same row
 * as a file saved to Media, or a link.
 */
export function FileMedia({ url, kind, name, host, inLibrary = false, actions }: {
  url: string
  kind: FileKind
  name?: string | null
  host?: string
  inLibrary?: boolean
  /** Hover icons (a reply's ref: Add as element, Save to / Open in Media): an audio's row end, under a picture or player. */
  actions?: ReactNode
}) {
  const intl = useContext(IntlContext)
  const [failed, setFailed] = useState(false)
  const shownHost = host || hostOf(url)
  const noPreview = intl
    ? intl.formatMessage({ id: "chat.media.no_preview", defaultMessage: "Can't preview this here" })
    : "Can't preview this here"
  if (kind === "link" || failed) {
    return (
      <span className="block" data-testid="chat-file" data-kind="link">
        <FileLink url={url} name={name} host={shownHost} chip />
        {failed && <span className="block text-xs text-faint">{noPreview}</span>}
      </span>
    )
  }
  const onError = () => setFailed(true)
  if (kind === "audio") {
    return (
      <span className="my-2 block" data-testid="chat-file" data-kind={kind}>
        <AudioRow src={url} name={name?.trim() || fileNameOf(url) || shownHost} onError={onError}
          className={cn("max-w-[88%]", actions && "group/file")} actionBeforeLength={Boolean(actions)}
          action={actions ?? <AudioAction url={url} inLibrary={inLibrary} />} />
      </span>
    )
  }
  const frame = "my-2 block max-w-full rounded-lg border border-border"
  return (
    <span className={cn("my-2 block", actions && "group/file")} data-testid="chat-file" data-kind={kind}>
      {kind === "image" && (
        <span className="block max-w-md">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={url} alt={name ?? ""} loading="lazy" referrerPolicy="no-referrer" onError={onError}
            className={cn(frame, "mb-1 h-auto max-h-[28rem]")} />
        </span>
      )}
      {kind === "video" && (
        <VideoPlayer wrapperClassName="max-w-md" src={withPosterFrame(url)} controls preload="metadata" playsInline aria-label={name || undefined}
          onError={onError} className={cn(frame, "mb-1 w-full max-w-md max-h-[28rem]")} />
      )}
      <span className="flex max-w-md items-center gap-1">
        <FileLink url={url} name={name} host={shownHost} />
        {actions}
      </span>
    </span>
  )
}

const ICON = "tap-target inline-flex size-8 items-center justify-center rounded-full text-dim no-underline transition-colors hover:bg-foreground/[0.08] hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"

/**
 * A reply's file's hover icons, as a file saved to Media has them (`SavedMediaCard`; a voice
 * MiniMax made had no way into Media or Elements): "Add as element" (an audio opens as a voice), and for a
 * connector's file "Save to Media" — both put the file in Media first (`POST …/media-refs/save`), its link
 * living only a while at the connector — then "Open in Media"; a connector's file keeps "Open link" too.
 */
function RefFileActions({ refId, item, save }: {
  refId: string
  item: MediaRefItem
  save?: (ref: string) => Promise<MediaRefSaved>
}) {
  const intl = useIntl()
  const addAsElement = useAddAsElement("chat_media")
  const library = !refId.includes(":")
  const [assetId, setAssetId] = useState<string | null>(library ? refId : null)
  const [saving, setSaving] = useState(false)
  const [voice, setVoice] = useState<MediaRefSaved["voice"]>(null)
  const text = (id: string, defaultMessage: string) => intl.formatMessage({ id, defaultMessage })
  const addLabel = text("elements.add_as.action", "Add as element")
  const saveLabel = text("chat.media.save_to_media", "Save to Media")
  const openLabel = text("studio.saved_media.open", "Open in Media")
  const linkLabel = text("chat.media.open_link", "Open link")

  const toMedia = async (): Promise<{ id: string; voice: MediaRefSaved["voice"]; audioN?: number | null } | null> => {
    if (assetId) return { id: assetId, voice }
    setSaving(true)
    try {
      const saved = await save!(refId)
      setAssetId(saved.asset_id)
      setVoice(saved.voice ?? null)
      return { id: saved.asset_id, voice: saved.voice ?? null, audioN: saved.audio_n }
    } catch (err) {
      reportClientError("Chat file: saving to Media failed:", err)
      toast.error(text("chat.media.save_failed", "Couldn’t save it to Media."), { description: apiErrorText(err, intl) })
      return null
    } finally {
      setSaving(false)
    }
  }
  const onAdd = async () => {
    const saved = await toMedia()
    if (saved) await addAsElement.start({ assetId: saved.id, voice: saved.voice })
  }
  const onSave = async () => {
    const saved = await toMedia()
    // An audio got its number in the chat with the save: the name the next message calls it by.
    if (saved) toast.success(text("chat.media.saved_to_media", "Saved to Media"),
      saved.audioN ? { description: chatFileName("audio", saved.audioN, intl) } : undefined)
  }
  const busy = saving || addAsElement.busy
  return (
    <span className="flex max-w-0 items-center gap-0.5 overflow-hidden opacity-0 transition-[max-width,opacity] group-hover/file:max-w-28 group-hover/file:opacity-100 group-has-[:focus-visible]/file:max-w-28 group-has-[:focus-visible]/file:opacity-100 [@media(hover:none)]:max-w-28 [@media(hover:none)]:opacity-100"
      data-testid="chat-file-actions">
      <Hint content={addLabel}>
        <button type="button" disabled={busy} onClick={() => void onAdd()} className={ICON} aria-label={addLabel}
          data-testid="chat-file-add-element">
          {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ElementsIcon className="size-4" aria-hidden />}
        </button>
      </Hint>
      {assetId ? (
        <Hint content={openLabel}>
          <Link href="/media-library" className={ICON} aria-label={openLabel} data-testid="chat-file-open-media">
            <Images className="size-4" aria-hidden />
          </Link>
        </Hint>
      ) : (
        <Hint content={saveLabel}>
          <button type="button" disabled={busy} onClick={() => void onSave()} className={ICON} aria-label={saveLabel}
            data-testid="chat-file-save-media">
            <Download className="size-4" aria-hidden />
          </button>
        </Hint>
      )}
      {!library && item.kind === "audio" && (
        <Hint content={linkLabel}>
          <a href={item.url} target="_blank" rel="noopener noreferrer nofollow" className={ICON} aria-label={linkLabel}
            data-testid="chat-file-link">
            <ExternalLink className="size-4" aria-hidden />
          </a>
        </Hint>
      )}
      {addAsElement.dialog}
    </span>
  )
}

type RefState = { item: MediaRefItem | null | undefined }

/** The ref's file: undefined while it resolves, null when it is not this chat's or the user's. */
function useMediaRef(ref: string): MediaRefItem | null | undefined {
  const resolver = useContext(MediaRefContext)
  const [state, setState] = useState<RefState & { ref: string }>(() => ({ ref, item: resolver ? resolver.peek(ref) : null }))
  const current = state.ref === ref ? state.item : resolver ? resolver.peek(ref) : null
  useEffect(() => {
    if (!resolver || current !== undefined) return
    let live = true
    resolver.get(ref).then((item) => {
      if (live) setState({ ref, item })
    })
    return () => {
      live = false
    }
  }, [resolver, ref, current])
  return current
}

function Unavailable({ alt }: { alt?: string }) {
  const intl = useContext(IntlContext)
  const text = intl
    ? intl.formatMessage({ id: "chat.media.unavailable", defaultMessage: "Media unavailable" })
    : "Media unavailable"
  return (
    <span className="text-xs text-muted-foreground" data-testid="inert-chat-media">
      {alt?.trim() ? `${alt.trim()} · ${text}` : text}
    </span>
  )
}

/** A reply's `![name](ref)`: the file it names once resolved, a quiet placeholder until then. */
export function RefMedia({ refId, alt }: { refId: string; alt?: string }) {
  const resolver = useContext(MediaRefContext)
  const item = useMediaRef(refId)
  if (item === undefined) {
    return <span className="my-2 block h-10 w-48 max-w-full animate-pulse rounded-lg bg-muted" data-testid="chat-file-loading" />
  }
  if (item === null) return <Unavailable alt={alt} />
  // A connector ref is `<call>:<n>`; a library file's ref is its id.
  const library = !refId.includes(":")
  const actions = item.kind === "link" || !(library || resolver?.save)
    ? undefined : <RefFileActions refId={refId} item={item} save={resolver?.save} />
  return <FileMedia url={item.url} kind={item.kind} name={item.name || alt} host={item.host} inLibrary={library} actions={actions} />
}

/** A reply's `[text](ref)`: a link to the file once resolved, its words alone otherwise. */
export function RefLink({ refId, children }: { refId: string; children?: ReactNode }) {
  const item = useMediaRef(refId)
  if (!item) return <span>{children}</span>
  return (
    <a href={item.url} target="_blank" rel="noopener noreferrer nofollow">
      {children}
    </a>
  )
}

const URLS = /https:\/\/[^\s<>"'\])]+/g

/** The direct image, video or audio file links of a user's own message, at most three. */
export function pastedFileLinks(text: string): { url: string; kind: Exclude<FileKind, "link"> }[] {
  const out: { url: string; kind: Exclude<FileKind, "link"> }[] = []
  for (const match of text.matchAll(URLS)) {
    const url = match[0].replace(/[.,;:!?]+$/, "")
    const kind = mediaKindOf(url)
    if (kind && !out.some((o) => o.url === url)) out.push({ url, kind })
    if (out.length === 3) break
  }
  return out
}

/** The files a user pasted by link, shown and playable in their bubble. */
export function PastedFiles({ text }: { text: string }) {
  const files = pastedFileLinks(text)
  if (files.length === 0) return null
  return (
    <span className="mt-3 block" data-testid="pasted-files">
      {files.map((f) => (
        <FileMedia key={f.url} url={f.url} kind={f.kind} name={fileNameOf(f.url)} />
      ))}
    </span>
  )
}

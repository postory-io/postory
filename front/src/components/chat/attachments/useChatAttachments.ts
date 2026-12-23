"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useIntl } from "react-intl"
import { useAccessState } from "@/hooks/useAccessState"
import { processImage } from "@/lib/imageProcessing"
import { chatPhotoFromLibrary, confirmedToChatPhoto, deleteChatPhoto, uploadChatPhoto, type ConfirmedChatPhoto } from "@/services/chatAttachments"
import { ALLOWED_AUDIO_TYPES, ALLOWED_VIDEO_TYPES, CHAT_DOCUMENT_TYPES, chatDocumentType } from "@/lib/mediaTypes"
import { referenceAudioSeconds } from "@/components/media/aiVideoText"
import type { MediaAsset } from "@/services/mediaLibrary"
import type { ChatPhoto } from "@/types/session"
import { NO_ATTACHED_POSTS, useAttachedPosts, type AttachedPostsController } from "./useAttachedPosts"
import { MAX_CHAT_DOCUMENTS, MAX_CHAT_PHOTOS, isRetryableUpload, localDocumentRefusal, localRefusal, photoRefusalMessage } from "./chatPhotoRefusal"

/** One photo in the composer's strip. */
export interface AttachmentItem {
  key: string
  /** Only a file supplied by the Try in chat action may leave when the example changes. */
  fromExample?: boolean
  name: string
  /** What the tile shows: the local file while it uploads, then the same; a restored photo its URL. */
  previewUrl: string | null
  video?: boolean
  /** An MP3/WAV audio (a video's audio): uploaded to the library and linked, as a video is. */
  audio?: boolean
  /** A PDF, DOCX, TXT or Markdown document: no picture, its name on the tile; sent as `document_ids`. */
  document?: boolean
  /** A video's or audio's length when the library knows it (the tile shows it at once). */
  durationSeconds?: number | null
  status: "uploading" | "ready" | "error"
  /** 0..100 while the browser reports it. */
  progress: number
  /** A library file being linked to the chat: shown at once from its own URL, no spinner (Send still waits). */
  linking?: boolean
  /** A line under a usable tile: an audio a video can't follow (not 2–15 s); it is still sent. */
  note?: string
  /** The worded refusal or failure, with `status: "error"`. */
  error?: string
  /** A failure "Retry" may fix (a network blip), not a refusal of the file. */
  retryable?: boolean
  /** The confirmed photo, once `ready`. */
  photo?: ChatPhoto
  /** One of the chat's own photos (already sent): its × takes it off this message only, never deletes it. */
  kept?: boolean
  /** The image put here to edit (a result's Edit, a post card's Edit with AI): the message is that change. */
  edit?: boolean
  /** A file of an element the text names by `@slug` (shown, never uploaded): its × takes the `@slug` out of the text. */
  element?: { slug: string; name: string }
}

/** How a card's photo comes in: `edit` marks it as the image to change. */
export interface AddOptions {
  edit?: boolean
}

export interface ChatAttachmentsController {
  /** Photos may be added here (off: read-only, or a composer without photos). */
  enabled: boolean
  items: AttachmentItem[]
  /** Something still uploads: Send waits. */
  isUploading: boolean
  /** At least one photo (or video, audio) is ready to send. */
  hasPhotos: boolean
  /** At least one document is ready to send: a message of documents alone is a message too. */
  hasDocuments: boolean
  /** A strip-wide line (the 11th photo), cleared by the next change. */
  notice: string | null
  addFiles: (files: Iterable<File>, options?: { fromExample: true }) => void
  /** Library files picked for this message: each linked to the chat by reference, shown at once. */
  addFromLibrary: (assets: LibraryPick[], options?: AddOptions) => void
  /** The chat's own photos for this message (an image's Edit): shown at once, never re-uploaded. */
  addExisting: (photos: ChatPhoto[], options?: AddOptions) => void
  /** The ready photo marked `edit` (none once its tile is removed or the strip is sent): `image_defaults.edit_photo_id`. */
  editPhotoId: string | null
  /** How many more photos this message may take (the library picker's limit). */
  room: number
  /** Bumped by `requestSource`: the composer's attach tile opens its From device / From library menu. */
  sourceRequest: number
  /** Offer the photo sources, as a click on the attach tile would (the start page's "Caption my photo"). */
  requestSource: () => void
  remove: (key: string) => void
  retry: (key: string) => void
  /** Another picture in a tile's place (Put on a background): the same tile, the library file `image` linked to the chat. */
  putPicture: (key: string, image: LibraryPick) => void
  /** The ready photos, in order, for a send; the strip empties. */
  takeForSend: () => ChatPhoto[]
  /** A failed send's photos, back at the start of the strip (`editPhotoId`: the one still the edit). */
  restore: (photos: ChatPhoto[], editPhotoId?: string | null) => void
  /** The saved posts this message brings (a chat's composer, Home's). */
  posts: AttachedPostsController
}

/** A composer without photos (the Formatter): nothing to add, nothing to send. */
export const NO_ATTACHMENTS: ChatAttachmentsController = {
  enabled: false,
  items: [],
  isUploading: false,
  hasPhotos: false,
  hasDocuments: false,
  notice: null,
  addFiles: () => {},
  addFromLibrary: () => {},
  addExisting: () => {},
  editPhotoId: null,
  room: 0,
  sourceRequest: 0,
  requestSource: () => {},
  remove: () => {},
  retry: () => {},
  putPicture: () => {},
  takeForSend: () => [],
  restore: () => {},
  posts: NO_ATTACHED_POSTS,
}

/** What a library pick needs: the asset, its name and its picture. */
export type LibraryPick = Pick<MediaAsset, "id" | "file_name" | "url"> & { media_type?: string; duration_seconds?: number | null }

let nextKey = 0
/** The strip with no photo marked as the edit. */
const unmarked = (items: AttachmentItem[]) => (items.some((item) => item.edit) ? items.map((item) => (item.edit ? { ...item, edit: undefined } : item)) : items)
/** Places left in a message: a failed tile takes none. */
const roomFor = (items: AttachmentItem[]) => Math.max(0, MAX_CHAT_PHOTOS - items.filter((item) => item.status !== "error").length)
const newKey = () => `photo-${++nextKey}`
/** Documents in a message so far: a failed tile takes no place. */
const documentsIn = (items: AttachmentItem[]) => items.filter((item) => item.document && item.status !== "error").length

/** Resize a large image before upload (the server re-encodes anyway); the original when the browser cannot. */
async function prepared(file: File): Promise<File> {
  try {
    return await processImage(file)
  } catch {
    return file
  }
}

/**
 * The composer's photo queue:
 * checks each file before upload (type, 8 MB, 10 a message), uploads it with
 * progress, removes a photo at once (its file too), retries a failed upload, and
 * hands the ready photos to a send — restored when that send fails. Unsent
 * photos are never deleted on unmount: a page handing its first turn to a new
 * chat unmounts its composer; the server sweeps what is never sent.
 */
export function useChatAttachments({ enabled, videos = false, documents = false, posts: takesPosts = false }: {
  enabled: boolean
  videos?: boolean
  /** The chat's own composer: PDF, DOCX, TXT or Markdown documents too, at most 5 a message. */
  documents?: boolean
  /** The user's saved posts too, at most 5 a message. */
  posts?: boolean
}): ChatAttachmentsController {
  const posts = useAttachedPosts(enabled && takesPosts)
  const { formatMessage } = useIntl()
  const { planFirst } = useAccessState()
  const [items, setItems] = useState<AttachmentItem[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  // The items every callback reads and writes (through `commit`, so it is never
  // behind the state); the files a retry re-sends; object URLs to revoke.
  const itemsRef = useRef<AttachmentItem[]>([])
  const controllers = useRef(new Map<string, AbortController>())
  const filesRef = useRef(new Map<string, File>())
  // A library pick's asset id, for the same Retry.
  const libraryRef = useRef(new Map<string, string>())
  const objectUrlsRef = useRef(new Map<string, string>())

  useEffect(() => {
    const urls = objectUrlsRef.current
    return () => { urls.forEach((url) => URL.revokeObjectURL(url)) }
  }, [])

  const commit = useCallback((next: AttachmentItem[]) => {
    itemsRef.current = next
    setItems(next)
  }, [])

  const update = useCallback((key: string, patch: Partial<AttachmentItem>) => {
    commit(itemsRef.current.map((item) => (item.key === key ? { ...item, ...patch } : item)))
  }, [commit])

  const forget = useCallback((key: string) => {
    filesRef.current.delete(key)
    libraryRef.current.delete(key)
    const url = objectUrlsRef.current.get(key)
    if (url) {
      URL.revokeObjectURL(url)
      objectUrlsRef.current.delete(key)
    }
  }, [])

  /** An audio no video model can follow (its length past the catalogue's): said under its tile; the server's check still decides. */
  const audioLengthNote = useCallback((seconds: number | null): string | null => {
    const [least, most] = referenceAudioSeconds()
    if (seconds == null || most === null || (seconds >= least - 0.2 && seconds <= most + 0.2)) return null
    return formatMessage({ id: "chat.attach.audio_ai_length", defaultMessage: "An AI video can follow {least}–{most} s of audio" }, { least, most })
  }, [formatMessage])

  /** Wait for a photo's confirm; one removed meanwhile is not kept. */
  const settle = useCallback(async (key: string, confirming: () => Promise<ConfirmedChatPhoto | null>) => {
    try {
      const confirmed = await confirming()
      if (!confirmed) return
      if (!itemsRef.current.some((item) => item.key === key)) {
        deleteChatPhoto(confirmed.id).catch(() => {})
        return
      }
      const photo = confirmedToChatPhoto(confirmed)
      // A document the server named nothing keeps the file's own name.
      if (photo.document && !photo.document.name) photo.document.name = itemsRef.current.find((item) => item.key === key)?.name ?? ""
      update(key, { status: "ready", progress: 100, photo, error: undefined, linking: undefined })
    } catch (err) {
      update(key, { status: "error", error: photoRefusalMessage(err, formatMessage, libraryRef.current.has(key)), retryable: isRetryableUpload(err), linking: undefined })
    }
  }, [update, formatMessage])

  const upload = useCallback((key: string, original: File) => settle(key, async () => {
    if (videos && (ALLOWED_VIDEO_TYPES.includes(original.type) || ALLOWED_AUDIO_TYPES.includes(original.type))) {
      const controller = new AbortController()
      controllers.current.set(key, controller)
      try {
        const { uploadLibraryFile } = await import("@/services/mediaLibrary")
        const asset = await uploadLibraryFile(original, progress => update(key, { progress }), null, controller.signal, false, "chat")
        controller.signal.throwIfAborted()
        if (asset.media_type === "audio") {
          update(key, { durationSeconds: asset.duration_seconds ?? null })
          const lengthNote = audioLengthNote(asset.duration_seconds ?? null)
          if (lengthNote) update(key, { note: lengthNote })
        }
        return chatPhotoFromLibrary(asset.id)
      } finally {
        controllers.current.delete(key)
      }
    }
    // A document goes as it is (its type already resolved by `addFiles`): the server reads its text at confirm.
    if (documents && CHAT_DOCUMENT_TYPES.includes(original.type)) return uploadChatPhoto(original, (progress) => update(key, { progress }))
    const file = await prepared(original)
    const refusal = localRefusal(file)
    if (refusal) {
      update(key, { status: "error", error: photoRefusalMessage(refusal, formatMessage), retryable: false })
      return null
    }
    return uploadChatPhoto(file, (progress) => update(key, { progress }))
  }), [settle, update, formatMessage, videos, documents, audioLengthNote])

  const copyFromLibrary = useCallback(
    (key: string, assetId: string) => settle(key, () => chatPhotoFromLibrary(assetId)),
    [settle],
  )


  const addFiles = useCallback((files: Iterable<File>, options?: { fromExample: true }) => {
    if (!enabled) return
    const incoming = Array.from(files)
    if (incoming.length === 0 || planFirst()) return
    const room = roomFor(itemsRef.current)
    let documentRoom = MAX_CHAT_DOCUMENTS - documentsIn(itemsRef.current)
    const added: AttachmentItem[] = []
    const toUpload: Array<[string, File]> = []
    let overflow = false
    let documentOverflow = false
    for (const incomingFile of incoming) {
      const key = newKey()
      const documentType = documents ? chatDocumentType(incomingFile) : null
      if (documentType) {
        // Its type from its extension when the browser named none (".md"): the upload and its PUT carry it.
        const file = incomingFile.type === documentType ? incomingFile : new File([incomingFile], incomingFile.name, { type: documentType })
        const refusal = localDocumentRefusal(file)
        if (refusal) {
          added.push({ key, name: file.name, previewUrl: null, document: true, status: "error", progress: 0, retryable: false, error: photoRefusalMessage(refusal, formatMessage) })
          continue
        }
        if (toUpload.length >= room || documentRoom <= 0) {
          if (toUpload.length >= room) overflow = true
          else documentOverflow = true
          continue
        }
        documentRoom -= 1
        filesRef.current.set(key, file)
        added.push({ key, name: file.name, previewUrl: null, document: true, status: "uploading", progress: 0 })
        toUpload.push([key, file])
        continue
      }
      const file = incomingFile
      const video = videos && ALLOWED_VIDEO_TYPES.includes(file.type)
      const audio = videos && ALLOWED_AUDIO_TYPES.includes(file.type)
      const refusal = video || audio ? null : localRefusal(file)
      // A file over 8 MB may still fit once resized: only type is final before that.
      if (refusal === "heic" || refusal === "type") {
        // Audio of another kind (flac, aac) is told what the chat takes, as the library says it.
        const error = videos && file.type.startsWith("audio/")
          ? formatMessage({ id: "chat.attach.error_audio_type", defaultMessage: "Only MP3, M4A, WAV or OGG audio can be added to the chat." })
          : documents && refusal === "type"
          ? formatMessage({ id: "chat.attach.error_type_any", defaultMessage: "Only photos, videos, audio, and PDF, DOCX, TXT or MD documents can be attached." })
          : photoRefusalMessage(refusal, formatMessage)
        added.push({ key, name: file.name, previewUrl: null, status: "error", progress: 0, retryable: false, error })
        continue
      }
      if (toUpload.length >= room) {
        overflow = true
        continue
      }
      const url = URL.createObjectURL(file)
      objectUrlsRef.current.set(key, url)
      filesRef.current.set(key, file)
      added.push({ key, name: file.name, previewUrl: url, ...(video && { video: true }), ...(audio && { audio: true }), status: "uploading", progress: 0 })
      toUpload.push([key, file])
    }
    setNotice(overflow
      ? formatMessage({ id: "chat.attach.too_many", defaultMessage: "At most {max} files per message — the rest were not added." }, { max: MAX_CHAT_PHOTOS })
      : documentOverflow
      ? formatMessage({ id: "chat.attach.too_many_documents", defaultMessage: "At most {max} documents per message — the rest were not added." }, { max: MAX_CHAT_DOCUMENTS })
      : null)
    if (options?.fromExample) added.forEach((item) => { item.fromExample = true })
    commit([...itemsRef.current, ...added])
    toUpload.forEach(([key, file]) => { void upload(key, file) })
  }, [enabled, formatMessage, upload, commit, videos, documents, planFirst])

  const addFromLibrary = useCallback((assets: LibraryPick[], options?: AddOptions) => {
    if (!enabled || assets.length === 0 || planFirst()) return
    const taking = assets.slice(0, roomFor(itemsRef.current))
    const base = options?.edit ? unmarked(itemsRef.current) : itemsRef.current
    const added: AttachmentItem[] = taking.map((asset) => {
      const key = newKey()
      libraryRef.current.set(key, asset.id)
      // Already stored: the tile is the file's own URL at once; the server links it (no upload).
      return {
        key, name: asset.file_name, previewUrl: asset.url, status: "uploading", progress: 0, linking: true,
        ...(asset.media_type === "video" && { video: true, durationSeconds: asset.duration_seconds ?? null }),
        ...(asset.media_type === "audio" && { audio: true, durationSeconds: asset.duration_seconds ?? null, note: audioLengthNote(asset.duration_seconds ?? null) ?? undefined }),
        ...(options?.edit ? { edit: true } : {}),
      }
    })
    setNotice(taking.length < assets.length
      ? formatMessage({ id: "chat.attach.too_many", defaultMessage: "At most {max} files per message — the rest were not added." }, { max: MAX_CHAT_PHOTOS })
      : null)
    commit([...base, ...added])
    added.forEach((item, i) => { void copyFromLibrary(item.key, taking[i].id) })
  }, [enabled, formatMessage, copyFromLibrary, commit, audioLengthNote, planFirst])

  const addExisting = useCallback((photos: ChatPhoto[], options?: AddOptions) => {
    if (!enabled) return
    const edit = !!options?.edit
    const ids = new Set(photos.map((photo) => photo.id))
    // A new edit's image is the one to change: an earlier mark goes; one already in the strip takes it.
    const base = edit
      ? unmarked(itemsRef.current).map((item) => (item.photo && ids.has(item.photo.id) ? { ...item, edit: true } : item))
      : itemsRef.current
    const shown = new Set(base.flatMap((item) => (item.photo ? [item.photo.id] : [])))
    const fresh = photos.filter((photo) => !shown.has(photo.id))
    const taking = fresh.slice(0, roomFor(base))
    if (taking.length === 0 && base === itemsRef.current) return
    commit([...base, ...taking.map((photo): AttachmentItem => ({
      key: newKey(), name: "", previewUrl: photo.url, status: "ready", progress: 100, photo, kept: true, ...(edit ? { edit: true } : {}),
    }))])
  }, [enabled, commit])

  const [sourceRequest, setSourceRequest] = useState(0)
  const requestSource = useCallback(() => setSourceRequest((n) => n + 1), [])

  const remove = useCallback((key: string) => {
    controllers.current.get(key)?.abort()
    const item = itemsRef.current.find((i) => i.key === key)
    if (!item) return
    if (item.photo && !item.kept) deleteChatPhoto(item.photo.id).catch(() => {})
    forget(key)
    commit(itemsRef.current.filter((i) => i.key !== key))
    setNotice(null)
  }, [forget, commit])

  const retry = useCallback((key: string) => {
    const file = filesRef.current.get(key)
    const assetId = libraryRef.current.get(key)
    const item = itemsRef.current.find((i) => i.key === key)
    if ((!file && !assetId) || !item || item.status !== "error" || !item.retryable) return
    update(key, { status: "uploading", progress: 0, error: undefined, retryable: undefined, ...(assetId && !file && { linking: true }) })
    if (file) void upload(key, file)
    else if (assetId) void copyFromLibrary(key, assetId)
  }, [update, upload, copyFromLibrary])

  const putPicture = useCallback((key: string, image: LibraryPick) => {
    const item = itemsRef.current.find((i) => i.key === key)
    if (!item) return
    // The picture it was made from stays in Media; an unsent copy of it here is done with.
    if (item.photo && !item.kept) deleteChatPhoto(item.photo.id).catch(() => {})
    forget(key)
    libraryRef.current.set(key, image.id)
    update(key, {
      name: image.file_name, previewUrl: image.url, status: "uploading", progress: 0, linking: true, photo: undefined, kept: undefined, fromExample: undefined,
    })
    void copyFromLibrary(key, image.id)
  }, [forget, update, copyFromLibrary])

  const takeForSend = useCallback((): ChatPhoto[] => {
    if (itemsRef.current.length === 0) return []
    const photos = itemsRef.current.flatMap((item) => (item.status === "ready" && item.photo ? [item.photo] : []))
    // Error tiles go with the send, photos or none: nothing of theirs was kept.
    itemsRef.current.forEach((item) => forget(item.key))
    commit([])
    setNotice(null)
    return photos
  }, [forget, commit])

  const restore = useCallback((photos: ChatPhoto[], editPhotoId?: string | null) => {
    if (photos.length === 0) return
    // A numbered photo is the chat's own (an Edit's): back as kept, never deleted by its ×.
    const back: AttachmentItem[] = photos.map((photo) => ({
      key: newKey(), name: photo.document?.name ?? "", previewUrl: photo.url, status: "ready", progress: 100, photo, kept: !!photo.n,
      ...(photo.document ? { document: true } : {}),
      ...(editPhotoId && photo.id === editPhotoId ? { edit: true } : {}),
    }))
    commit([...back, ...itemsRef.current])
  }, [commit])

  return useMemo(() => ({
    enabled,
    items,
    isUploading: items.some((item) => item.status === "uploading"),
    hasPhotos: items.some((item) => item.status === "ready" && !item.document),
    hasDocuments: items.some((item) => item.status === "ready" && item.document),
    notice,
    addFiles,
    addFromLibrary,
    addExisting,
    editPhotoId: items.find((item) => item.edit && item.status === "ready" && item.photo)?.photo?.id ?? null,
    room: roomFor(items),
    sourceRequest,
    requestSource,
    remove,
    retry,
    putPicture,
    takeForSend,
    restore,
    posts,
  }), [enabled, items, notice, addFiles, addFromLibrary, addExisting, sourceRequest, requestSource, remove, retry, putPicture, takeForSend, restore, posts])
}

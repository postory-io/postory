import { useCallback, useEffect, useRef } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { MAX_MEDIA_PER_POST, useMediaUpload } from "@/hooks/useMediaUpload"
import { useNetworks } from "@/contexts/NetworksContext"
import { composerVideoMax, mediaMaxPerPart } from "@/lib/networkLimits"
import { settingsValues } from "@/components/post/ComposerNetworkSettings"
import { scheduleToIso } from "@/components/post/composerScheduleDiff"
import { createPost } from "@/services/posts"
import { isLimitError, isXReauthError } from "@/services/api"
import { reportClientError } from "@/lib/reportClientError"
import { refusalDetail } from "@/lib/apiErrorText"
import { uploadedMediaToPostMedia } from "@/hooks/media/mediaUploadItems"
import { useThreadUploads } from "@/hooks/media/useThreadUploads"
import type { AttachedMedia } from "@/services/mediaLibrary"
import type { PartPlacement, PostMediaResponse } from "@/services/media"
import type { Post, PostMedia } from "@/types/post"
import type { ChatPhoto } from "@/types/session"
import { useChatPosts } from "@/components/chat/attachments/ChatPostsContext"
import type { ComposerAssistantStateStage } from "@/components/post/composerContext"
import { useComposerLibrarySeed } from "@/components/post/useComposerLibrarySeed"

export function useComposerMedia(ctx: ComposerAssistantStateStage) {
  const {
    initialPost, newPostContent, newPostConnectionId, newPostTopicTag, newPostCommunityId,
    newPostShareWithFollowers, newPostIsGhost, setHasPendingEdits, isThread, threadPartsRef, setThreadMedia, setThreadInitialParts, bumpLiveParts,
    isPreparingMediaDraft, setIsPreparingMediaDraft, draftPostId, setDraftPostId, draftPostIdRef,
    pendingFilesRef, connectionPlatformSettingsPayload, sessionId, noteMediaStandIn, deferMediaRemoval, deferMediaReorder, eventDate,
    connectors, selectedPublishAccounts, selectedScheduleAccounts, settingsForConnection, chatPostId,
  } = ctx
  const intl = useIntl()
  const { formatMessage } = intl
  // The ticked channels (else the composer's own account) and each one's
  // chosen post type: the uploader takes as many videos as the widest of them
  // (an Instagram carousel's 20); each account's check names the one that
  // takes fewer (X: one). One while none is known.
  useNetworks() // the caps are the network registry's: re-render when it arrives
  const tickedIds = new Set([...selectedPublishAccounts, ...selectedScheduleAccounts])
  const destinationIds = tickedIds.size > 0 ? [...tickedIds] : newPostConnectionId ? [newPostConnectionId] : []
  const destinations = destinationIds.map((id) => connectors.find((connector) => connector.id === id))
  const postTypeIds = destinations.map((connector) => connector ? settingsValues(settingsForConnection(connector.id)).post_type : undefined)
  const maxVideos = composerVideoMax(destinations, postTypeIds)
  const maxMedia = Math.min(mediaMaxPerPart(destinations, postTypeIds), MAX_MEDIA_PER_POST)

  const initialMedia = initialPost?.media ?? []
  const {
    media: newPostMedia,
    uploads: newPostUploads,
    addFiles: addMediaFiles,
    retryUpload: retryMediaUpload,
    cancelUpload: cancelMediaUpload,
    deleteMedia: deleteNewPostMedia,
    reorderMedia: reorderNewPostMedia,
    syncMedia: syncNewPostMedia,
    appendMedia: appendNewPostMedia,
    updateMedia: updateNewPostMedia,
    reset: resetMedia,
    abortUploads: abortMediaUploads,
  } = useMediaUpload(draftPostId ?? initialPost?.id ?? "", initialMedia, sessionId, maxMedia, maxVideos, noteMediaStandIn, deferMediaRemoval, deferMediaReorder)
  // A thread's uploads live here, above its editor (rebuilt on a tab switch
  // or a rewrite): a file landing while no editor holds its part joins the
  // composer's parts, so the save and the preview carry what the user picked.
  const landThreadFileAway = useCallback((media: PostMediaResponse, index: number) => {
    setHasPendingEdits(true)
    const item = uploadedMediaToPostMedia(media)
    const parts = threadPartsRef.current
    if (!isThread || parts.length === 0) {
      appendNewPostMedia([item])
      return
    }
    const at = index >= 0 && index < parts.length ? index : parts.length - 1
    threadPartsRef.current = parts.map((part, i) => i === at && !part.mediaIds.includes(item.id)
      ? { ...part, mediaIds: [...part.mediaIds, item.id] } : part)
    setThreadMedia((previous) => previous.some((m) => m.id === item.id) ? previous : [...previous, item])
    bumpLiveParts()
  }, [isThread, appendNewPostMedia, setHasPendingEdits, threadPartsRef, setThreadMedia, bumpLiveParts])
  const threadUploads = useThreadUploads({ sessionId, onStandIn: noteMediaStandIn, onLandedAway: landThreadFileAway })
  const plainPostIsUploading = isPreparingMediaDraft ||
    newPostUploads.some((upload) => upload.status === "uploading")
  const plainPostHasUploadErrors = newPostUploads.some((upload) => upload.status === "error")
  // Both uploaders count, whichever view shows: a single post's upload still
  // running when it became a thread lands on the post unseen, so nothing saves
  // before it does (Add to thread waits for it too).
  const mediaIsUploading = plainPostIsUploading || threadUploads.isUploading
  const mediaHasUploadErrors = isThread
    ? threadUploads.hasUploadErrors
    : plainPostHasUploadErrors
  const deliveryMediaReady = !mediaIsUploading && !mediaHasUploadErrors

  // Process pending files once draftPostId is set and hook has re-rendered
  useEffect(() => {
    if (draftPostId && pendingFilesRef.current) {
      const files = pendingFilesRef.current
      pendingFilesRef.current = null
      addMediaFiles(files)
    }
  }, [draftPostId, addMediaFiles])

  // Lazily create the draft post that all media uploads target (create flow).
  // In edit mode, the post already exists so this short-circuits.
  const ensureDraftPostPromiseRef = useRef<Promise<string> | null>(null)
  const createdDraftRef = useRef<Post | null>(null)
  const ensureDraftPost = useCallback(async (): Promise<string> => {
    if (draftPostIdRef.current) return draftPostIdRef.current
    if (ensureDraftPostPromiseRef.current) return ensureDraftPostPromiseRef.current
    const promise = (async () => {
      setIsPreparingMediaDraft(true)
      const post = await createPost(
        newPostContent.trim() || " ",
        undefined,
        newPostConnectionId ?? undefined,
        newPostTopicTag ?? undefined,
        newPostCommunityId ?? undefined,
        newPostShareWithFollowers,
        undefined,
        newPostIsGhost,
        // The date the composer shows: without it the draft takes the time it is made, and the first autosave would
        // read the two as a change made here.
        scheduleToIso(eventDate) ?? undefined,
        undefined,
        undefined,
        connectionPlatformSettingsPayload,
      )
      createdDraftRef.current = post
      draftPostIdRef.current = post.id
      setDraftPostId(post.id)
      return post.id
    })()
    ensureDraftPostPromiseRef.current = promise
    try {
      return await promise
    } finally {
      ensureDraftPostPromiseRef.current = null
      setIsPreparingMediaDraft(false)
    }
  }, [newPostContent, newPostConnectionId, newPostTopicTag, newPostCommunityId, newPostShareWithFollowers, newPostIsGhost, eventDate, connectionPlatformSettingsPayload])

  /** `standsInFor`: the expired file the first one replaces (a re-upload, on a saved post). */
  const handleAddMedia = useCallback(async (files: File[], standsInFor?: string) => {
    setHasPendingEdits(true)
    if (draftPostIdRef.current) {
      addMediaFiles(files, standsInFor)
      return
    }
    try {
      pendingFilesRef.current = files
      await ensureDraftPost()
    } catch (err) {
      pendingFilesRef.current = null
      // Without this the upload button just looks broken — no thumbnails,
      // no error, nothing retried. Plan limits and the X reconnect prompt already
      // have their own global dialogs, so only the unexplained cases get a toast.
      reportClientError("create draft for media", err)
      if (!isLimitError(err) && !isXReauthError(err)) {
        toast.error(formatMessage({ id: "composer.media.attach_failed", defaultMessage: "Couldn't attach media — please try again" }), {
          description: refusalDetail(err, intl),
        })
      }
    }
  }, [addMediaFiles, ensureDraftPost, formatMessage, intl])

  /** Files a dialog put on the post (it exists by then); `replacedId`: the one an AI image edit took the place of. */
  const appendLibraryMedia = useCallback((attached: AttachedMedia[], replacedId?: string | null) => {
    if (attached.length === 0) return
    setHasPendingEdits(true)
    if (replacedId) noteMediaStandIn(attached[0].id, replacedId)
    appendNewPostMedia(attached.map(uploadedMediaToPostMedia), replacedId)
  }, [appendNewPostMedia, setHasPendingEdits, noteMediaStandIn])

  /**
   * A file of the post changed in place (its alt text, its picture on a background): every copy the composer holds
   * takes it — the single post's, the thread's and the parts a tab switch rebuilds the editor from.
   */
  const updateComposerMedia = useCallback((item: PostMedia) => {
    const put = (list: PostMedia[]) => list.some((m) => m.id === item.id) ? list.map((m) => (m.id === item.id ? item : m)) : list
    updateNewPostMedia(item)
    setThreadMedia(put)
    setThreadInitialParts((parts) => parts.some((part) => part.media.some((m) => m.id === item.id))
      ? parts.map((part) => ({ ...part, media: put(part.media) })) : parts)
  }, [updateNewPostMedia, setThreadMedia, setThreadInitialParts])

  /** Put on a background: the tile shows it now, the save gives it to the post. */
  const stageMediaPicture = useCallback((item: PostMedia) => {
    setHasPendingEdits(true)
    updateComposerMedia(item)
  }, [setHasPendingEdits, updateComposerMedia])

  // "From this chat" (opened from a chat): the photo onto the post being edited, as a library pick; a save waits
  // for it as for a file on its way. Its new media, or null with the reason said.
  const chatPosts = useChatPosts()
  const attachChatPhoto = useCallback(async (photo: ChatPhoto, placement?: PartPlacement): Promise<AttachedMedia | null> => {
    const draftId = draftPostIdRef.current
    if (!chatPosts || !chatPostId || !draftId) return null
    setIsPreparingMediaDraft(true)
    try {
      return await chatPosts.attachInWindow(photo, chatPostId, { draftId, placement })
    } finally {
      setIsPreparingMediaDraft(false)
    }
  }, [chatPosts, chatPostId, draftPostIdRef, setIsPreparingMediaDraft])

  // Opened with library files (the Media page): they go on the draft as a pick would.
  useComposerLibrarySeed(ctx, { ensureDraftPost, appendLibraryMedia })

  const hasMedia = newPostMedia.length > 0 || newPostUploads.length > 0

  return {
    newPostMedia, newPostUploads, retryMediaUpload, cancelMediaUpload, deleteNewPostMedia,
    reorderNewPostMedia, syncNewPostMedia, resetMedia, abortMediaUploads, mediaIsUploading, mediaHasUploadErrors,
    deliveryMediaReady, ensureDraftPostPromiseRef, createdDraftRef, ensureDraftPost, handleAddMedia, hasMedia,
    appendLibraryMedia, attachChatPhoto, updateComposerMedia, stageMediaPicture, composerMaxMedia: maxMedia, composerMediaTargets: destinations, composerMaxVideos: maxVideos, threadUploads,
  }
}

"use client"

import { type ReactNode, useEffect, useRef, useCallback, useState, forwardRef, useImperativeHandle } from "react"
import { flushSync } from "react-dom"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { autoSizeTextarea } from "@/lib/autoSizeTextarea"
import { MediaGallery } from "@/components/post/MediaGallery"
import type { MediaTarget } from "@/lib/networkLimits"
import { AiImageButton } from "@/components/media/AiImageButton"
import { AiVideoButton } from "@/components/media/AiVideoButton"
import { videoFreePlaces } from "@/components/post/libraryPickRules"
import { CreateInChatButton, usePostCreateInChat } from "@/components/create/PostCreateInChat"
import { attachFromLibrary } from "@/services/mediaLibrary"
import type { AiImageSource } from "@/components/media/aiImageAnalytics"
import { MediaAltBadge } from "@/components/post/MediaAltBadge"
import { MediaBackdropBadge } from "@/components/post/MediaBackdropBadge"
import { MentionAutocomplete } from "@/components/mentions/MentionAutocomplete"
import { liveMedia, uploadedMediaToPostMedia } from "@/hooks/media/mediaUploadItems"
import type { ThreadUploads } from "@/hooks/media/useThreadUploads"
import { pickReplacementMedia } from "@/components/post/pickReplacementMedia"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { PartDelayControl } from "@/components/post/PartDelayControl"
import { RailReadOnlyWait } from "@/components/post/AccountTabExtras"
import {
  PART_NARROW_LABEL, PartBarDivider, PartCard, PartConnector, PartCounter, PartFormatTools, PartMediaMenu, PartMoveButtons, PartRemoveButton,
} from "@/components/post/PartCard"
import { VerifiedBadge } from "@/components/ui/verified-badge"
import { copiedPhotoKeys } from "@/components/chat/attachments/AddToPostMenu"
import { photoFileKey } from "@/components/chat/attachments/ChatPostsContext"
import { useThreadComposer, maxMediaPerPart, type EditorPart, type InitialPart } from "@/hooks/useThreadComposer"
import type { PartPlacement, PostMediaResponse } from "@/services/media"
import type { PartInput, PostMedia } from "@/types/post"
import type { ChatPhoto } from "@/types/session"
import type { ConnectorResponse } from "@/types/connector"
import { atHandle } from "@/lib/platformNames"

interface ThreadComposerProps {
  /** Post the media uploads target (may be null until lazily created via ensurePostId). */
  postId: string | null
  sessionId?: string
  platform: string | null
  /** Media per part on every destination of this text (the strictest); else the shown platform's. */
  mediaTargets?: MediaTarget[]
  mediaCap?: number
  /** Videos a part takes (`composerVideoMax`); one by default. */
  maxVideos?: number
  /** Account identity, repeated as avatar + name on each part (X-style). */
  userName?: string | null
  userAvatarUrl?: string | null
  verifiedType?: string | null
  /** Initial ordered parts (part 1 first), each with its own media. */
  initialParts: InitialPart[]
  /** Emits the full ordered PartInput[] (with media_ids) on every change. */
  onChange: (parts: PartInput[]) => void
  /** Reports whether every part is valid (non-empty or has media, within char limit). */
  onValidityChange?: (valid: boolean) => void
  /**
   * Every part's media, flattened. PartInput carries only media_ids, so this is
   * the parent's only view of attachment metadata (size, type) — used for
   * per-platform pre-flight checks the composer owns.
   */
  onMediaChange?: (media: PostMedia[]) => void
  /** A file changed in place (its alt text): the parent's copy of it. */
  onMediaUpdated?: (item: PostMedia) => void
  /** Offers "Put on a background" on each image: told of the file with its new picture, which the parent's save sends. */
  onPictureStaged?: (item: PostMedia) => void
  /** Reports pending/failed attachments so parent delivery actions can stay safe. */
  onUploadStateChange?: (state: { isUploading: boolean; hasUploadErrors: boolean }) => void
  /** Lazily create/resolve the post_id before the first upload. */
  ensurePostId?: () => Promise<string>
  /** Removing the last part converts the thread back to a plain single post. */
  onUnthread?: (survivor: PartInput) => void
  /** Off: no part arrows or trash (a lone shared part whose un-thread would change nothing). */
  partControls?: boolean
  /** Collapses the composer back to the compact preview (flushing edits). */
  onCollapse?: () => void
  /** Called right before a part's file picker opens (to suppress blur-collapse). */
  onMediaPickerOpen?: () => void
  /**
   * Render every part in full with no per-part clipping or "Show less posts"
   * collapse button (used on the chat page where the full thread is always shown).
   */
  alwaysExpanded?: boolean
  /** Off: account variants show the shared parts' media by position and cannot change it. */
  mediaEditable?: boolean
  /** With media not editable here: its buttons stand on each part, shut, saying this. */
  mediaSharedReason?: string
  /** Offer a "+ wait" before each part 2..N (the composer's shared text). */
  showDelays?: boolean
  /** The account whose @-mentions each part's field suggests (none: no list). */
  mentionConnectionId?: string | null
  /** The post's networks: set, each image gets an alt text badge. */
  altPlatforms?: string[]
  /**
   * The composer's editor: each part's media in this network's feed layout
   * (null: several networks, X's), capped to sit whole beside the text.
   * Absent: X's layout at a card's size (a post card's inline editor).
   */
  mediaPlatform?: string | null
  /** Offer "From library" beside each part's upload button. */
  libraryEnabled?: boolean
  /** Generate image on each part; unset: wherever From library is offered. */
  aiImageEnabled?: boolean
  /** Where Generate image opens from, for analytics (default: a post card). */
  aiImageSource?: AiImageSource
  /** Where From library opens from, for analytics. */
  librarySurface?: string
  /** A chat's card, or the Edit Post window opened from one: "From this chat" on each part (`postId`: the board post). Unset, not offered. */
  chatPhotos?: ThreadChatPhotos
  /** A part's files changed on the server itself (an AI image put on, a file taken off or moved). */
  onMediaChanged?: () => void
  /** The chat card's "Put on a background" on a part's image (`useCardBackdrop`), saved at once. */
  pictureBadge?: (item: PostMedia, onChanged?: (item: PostMedia) => void) => ReactNode
  /** An account's own copy: the Original's waits by position, shown read only. */
  readOnlyDelays?: (number | null)[]
  /**
   * A file now stands in for one the server already took off the post (an AI
   * edit's slot, a restore or re-upload of an expired file): edit-mode Discard
   * keeps it.
   */
  onStandIn?: (newId: string, oldId: string) => void
  /**
   * The parts' uploads, owned by the parent so a rebuild of this editor (a tab
   * switch) keeps the files still uploading. Unset: its own.
   */
  uploads?: ThreadUploads
  /** A file the saved post holds, taken off here: marked, deleted after the save (`useThreadComposer`). */
  deferMediaRemoval?: (mediaId: string) => boolean
  /** A part's new file order on a saved post: shown here, sent by the save. */
  deferMediaReorder?: () => boolean
  disabled?: boolean
  /**
   * Each later part's account avatar on a rail left of the cards, part 1's in
   * the host card's header (a post card, X-style). Off (the composer modal):
   * the cards stand on the pane's edge, a line joining each later one to part 1.
   */
  avatarRail?: boolean
  /** Part 1 shows its account's avatar and name too: the card's header is of several channels, not its own. */
  firstPartIdentity?: boolean
  /** Off the avatar rail: a card follows the last part (the first comment), so its line runs on. */
  trailingConnector?: boolean
  /** Each part's count is against these destinations' limits (the tightest); unset: the platform's. */
  counterConnectors?: (Pick<ConnectorResponse, "platform"> & Partial<Pick<ConnectorResponse, "text_limits">>)[]
  /** The composer modal: ⌘B/I/U work in its fields, so the format tooltips name them. */
  formatShortcuts?: boolean
  /** The one part (1-based) the assistant works on: outlined. */
  pickedPart?: number | null
  className?: string
}

/** Imperative handle so a parent (e.g. the footer "+" button) can add a part. */
export interface ThreadComposerHandle {
  addPart: () => void
}

/** A chat photo onto a part being edited: the card saves what is unsaved, copies it on and hands its media back. */
export interface ThreadChatPhotos {
  postId: string
  /** The Edit Post window's parts: a photo goes on as a library pick, on a part not written yet too. */
  inWindow?: boolean
  /**
   * `part`: the part's saved number (1-based), read once the edits are saved; `placement`: where a library pick for
   * the part goes; `land`: the post's media after it, the new file (its id) onto the part. True when it went on.
   */
  attach: (photo: ChatPhoto, place: {
    part: () => number
    placement: PartPlacement | undefined
    land: (media: PostMediaResponse[], mediaId?: string | null) => void
  }) => Promise<boolean>
}

const ignore = () => {}
const noPost = async () => ""

const isFilled = (part: EditorPart) => part.content.trim().length > 0 || part.media.length > 0

/** Max rendered height (px) for a part that isn't being edited. ~5 lines. */
const COLLAPSED_MAX_HEIGHT = 120

/**
 * Auto-resizing textarea that grows with its content while being edited, and
 * clips to a few lines (with a fade hint) when `collapsed` — so only the part
 * the user is editing shows its full text. Reports via `onOverflowChange`
 * whether the content is tall enough to be clipped, so the parent can offer a
 * "Show more / Show less" toggle.
 */
function AutoTextarea({
  value,
  onChange,
  placeholder,
  disabled,
  collapsed,
  onFocus,
  onOverflowChange,
  mentionConnectionId,
}: {
  value: string
  onChange: (value: string) => void
  placeholder: string
  disabled?: boolean
  collapsed?: boolean
  onFocus?: () => void
  onOverflowChange?: (overflow: boolean) => void
  mentionConnectionId?: string | null
}) {
  const ref = useRef<HTMLTextAreaElement>(null)
  const [overflow, setOverflow] = useState(false)

  // Only browsers without `field-sizing: content` need JS here — the class on
  // the textarea covers the rest. autoSizeTextarea owns that guard AND restores
  // the surrounding scroll position, which the bare collapse did not: shrinking
  // the element to measure it makes the browser clamp every scrollable
  // ancestor's scrollTop, so a keystroke mid-thread jumped the view upward.
  const resize = useCallback(() => {
    autoSizeTextarea(ref.current)
  }, [])

  useEffect(() => {
    resize()
  }, [value, resize])

  // scrollHeight reflects the full content height regardless of the collapsed
  // max-height cap, so it tells us whether a toggle is warranted in either state.
  useEffect(() => {
    const el = ref.current
    if (!el) return
    setOverflow(el.scrollHeight > COLLAPSED_MAX_HEIGHT + 2)
  }, [collapsed, value])

  useEffect(() => {
    onOverflowChange?.(overflow)
  }, [overflow, onOverflowChange])

  return (
    <div className="relative">
      <textarea
        ref={ref}
        value={value}
        disabled={disabled}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        onInput={resize}
        onFocus={onFocus}
        rows={1}
        style={collapsed ? { maxHeight: COLLAPSED_MAX_HEIGHT } : undefined}
        className={cn(
          "block w-full resize-none border-0 bg-transparent p-0 text-md leading-relaxed shadow-none outline-none",
          "focus-visible:ring-0 field-sizing-content min-h-0 overflow-hidden",
          "placeholder:text-muted-foreground",
          collapsed && "cursor-pointer",
          collapsed && overflow && "[mask-image:linear-gradient(to_bottom,black_calc(100%-2rem),transparent)]",
          disabled && "cursor-not-allowed opacity-60",
        )}
      />
      {mentionConnectionId !== undefined && (
        <MentionAutocomplete textareaRef={ref} connectionId={mentionConnectionId} disabled={disabled} />
      )}
    </div>
  )
}

export const ThreadComposer = forwardRef<ThreadComposerHandle, ThreadComposerProps>(function ThreadComposer({
  postId,
  sessionId,
  platform,
  mediaCap, mediaTargets,
  maxVideos,
  userName,
  userAvatarUrl,
  verifiedType,
  initialParts,
  onChange,
  onValidityChange,
  onMediaChange,
  onMediaUpdated,
  onPictureStaged,
  onUploadStateChange,
  ensurePostId,
  onUnthread,
  partControls = true,
  onCollapse,
  onMediaPickerOpen,
  alwaysExpanded = false,
  mediaEditable = true,
  mediaSharedReason,
  showDelays = false,
  mentionConnectionId,
  altPlatforms,
  mediaPlatform,
  libraryEnabled = false,
  aiImageEnabled,
  aiImageSource,
  librarySurface,
  chatPhotos,
  onMediaChanged,
  pictureBadge,
  readOnlyDelays,
  onStandIn,
  uploads,
  deferMediaRemoval,
  deferMediaReorder,
  disabled = false,
  avatarRail = true,
  firstPartIdentity = false,
  trailingConnector = false,
  counterConnectors,
  formatShortcuts = false,
  pickedPart = null,
  className,
}: ThreadComposerProps, ref) {
  const { formatMessage } = useIntl()
  // The post editor's Create image / Create video; a chat's post card has none and keeps its Generate windows.
  const createInChat = usePostCreateInChat()
  const composer = useThreadComposer({ postId, sessionId, platform, mediaCap, maxVideos, initialParts, ensurePostId, onUnthread, onStandIn, uploads, deferMediaRemoval, deferMediaReorder, mediaEditable })
  const { parts, uploadsByKey, isValid, isUploading, hasUploadErrors } = composer

  // The part currently being edited shows its full text; others stay clipped.
  // Multi-part only — a lone part is always shown in full.
  const [activeKey, setActiveKey] = useState<string | null>(null)
  // Parts the user manually expanded via "Show more" (read full text without editing).
  const [expandedKeys, setExpandedKeys] = useState<Set<string>>(() => new Set())
  // Parts whose text is tall enough to be clipped — reported by each textarea.
  const [overflowKeys, setOverflowKeys] = useState<Set<string>>(() => new Set())

  const reportOverflow = useCallback((key: string, overflow: boolean) => {
    setOverflowKeys((prev) => {
      if (overflow === prev.has(key)) return prev
      const next = new Set(prev)
      if (overflow) next.add(key)
      else next.delete(key)
      return next
    })
  }, [])

  const toggleExpanded = useCallback((key: string) => {
    setExpandedKeys((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }, [])

  useImperativeHandle(ref, () => ({ addPart: composer.addPart }), [composer.addPart])

  // Emit current parts (with media_ids) on every change.
  useEffect(() => {
    onChange(composer.toPartInputs())
    onMediaChange?.(parts.flatMap((p) => p.media))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [parts])

  useEffect(() => {
    onValidityChange?.(isValid)
  }, [isValid, onValidityChange])

  useEffect(() => {
    onUploadStateChange?.({ isUploading, hasUploadErrors })
  }, [isUploading, hasUploadErrors, onUploadStateChange])

  const chatFor = (key: string, index: number) => chatPhotos ? {
    postId: chatPhotos.postId,
    media: parts[index].media,
    // A part with nothing on it is on no saved post yet (a save drops it): nothing to put a photo on.
    shut: !chatPhotos.inWindow && index > 0 && !isFilled(parts[index])
      ? formatMessage({ id: "post_studio.thread.chat_photo_empty_part", defaultMessage: "Write this part first" })
      : null,
    pick: (photo: ChatPhoto) => chatPhotos.attach(photo, {
      part: () => composer.currentParts().filter((p, i) => i === 0 || isFilled(p)).findIndex((p) => p.key === key) + 1,
      placement: composer.placementFor(key),
      land: (media, mediaId) => {
        const held = new Set(composer.currentParts().flatMap((p) => p.media.map((m) => m.id)))
        const copy = photoFileKey(photo.id)
        const added = media.filter((m) => !held.has(m.id) && (mediaId ? m.id === mediaId : copiedPhotoKeys([m]).has(copy))).slice(-1)
        // In the parts at once: the next save lists the file, and never takes it for one removed here.
        if (added.length > 0) flushSync(() => composer.appendMedia(key, added.map(uploadedMediaToPostMedia)))
      },
    }),
  } : undefined

  const displayName = userName ? atHandle(userName, platform) : formatMessage({ id: "post_studio.thread.user", defaultMessage: "User" })
  const limitConnectors = counterConnectors ?? (platform ? [{ platform }] : [])

  return (
    // The avatar rail: -ml-12 pulls it flush under the parent card's part-1
    // avatar (avatar 36px + gap 12px), so every part lines up vertically X-style.
    <div data-part-list="" className={cn("flex flex-col", avatarRail ? "-ml-12" : "gap-3", className)}>
      {parts.map((part, index) => {
        const isLast = index === parts.length - 1
        const uploads = uploadsByKey[part.key] || []
        const maxMedia = mediaCap ?? maxMediaPerPart(platform)
        const liveCount = liveMedia(part.media).length + uploads.filter((u) => u.status !== "error").length
        // A non-active part shows full text only while the user is editing it
        // (focused) or has explicitly expanded it via "Show more".
        const isActive = activeKey === part.key
        const collapsed = !alwaysExpanded && parts.length > 1 && !isActive && !expandedKeys.has(part.key)
        // Offer the toggle on any long, non-active part (clipped or expanded).
        const showToggle = !alwaysExpanded && parts.length > 1 && !isActive && overflowKeys.has(part.key)
        // Removing a part takes its text and media: one with either asks first.
        // (A lone part's trash only un-threads, which is harmless.)
        // A version's part takes its text alone: the shared media stays at its place.
        const isEmpty = part.content.trim().length === 0
          && (!mediaEditable || (part.media.length === 0 && uploads.length === 0))
        const lone = parts.length <= 1
        const removeLabel = lone
          ? formatMessage({ id: "post_studio.thread.convert_single", defaultMessage: "Convert to single post" })
          : formatMessage({ id: "post_studio.thread.remove_part", defaultMessage: "Remove part {part}" }, { part: index + 1 })
        const hasIdentity = Boolean(userName || userAvatarUrl)
        const showIdentity = hasIdentity && (index > 0 || firstPartIdentity)
        const placement = composer.placementFor(part.key)
        // A chat's saved part takes an AI file by its own segment: with none, part 1 was checked for its room
        // ("a photo and a video don't mix") though the file is for this part.
        const aiSegmentId = placement?.segmentId ?? (sessionId ? part.segmentId : undefined)
        const aiImage = mediaEditable && (aiImageEnabled ?? libraryEnabled) && ensurePostId
        const mediaShut = !mediaEditable && mediaSharedReason
        const delay = index > 0 && showDelays ? (
          <PartDelayControl
            variant="rail"
            value={part.delaySeconds ?? null}
            onChange={(seconds) => composer.setDelay(part.key, seconds)}
            disabled={disabled}
            label={formatMessage({ id: "composer.delay.part", defaultMessage: "part {part}" }, { part: index + 1 })}
          />
        ) : !showDelays && index > 0 && readOnlyDelays?.[index] ? <RailReadOnlyWait seconds={readOnlyDelays[index]!} /> : null

        const card = (
          <PartCard
            // A file dropped or pasted on the part lands on it, as its Upload (`addFiles` checks its room).
            picked={pickedPart === index + 1}
            onFiles={mediaEditable && !disabled ? (files) => composer.addFiles(part.key, files) : undefined}
            header={showIdentity ? (
              <span className="inline-flex min-w-0 items-center gap-0.5 truncate font-semibold text-foreground">
                <span className="ltr-run">{displayName}</span>
                <VerifiedBadge type={verifiedType} />
              </span>
            ) : undefined}
            tools={(
              <>
                {mediaEditable && (
                  <PartMediaMenu
                    onFiles={(files) => composer.addFiles(part.key, files)}
                    mediaCount={liveCount}
                    maxMedia={maxMedia}
                    disabled={disabled}
                    onPickStart={onMediaPickerOpen}
                    library={libraryEnabled && ensurePostId ? {
                      // On its part as an upload is (`placementFor`).
                      postId,
                      ensurePostId,
                      placement,
                      media: part.media,
                      platforms: mediaTargets ?? [platform],
                      surface: librarySurface ?? "composer",
                      sessionId,
                      onAttached: (media) => composer.appendMedia(part.key, media.map(uploadedMediaToPostMedia)),
                    } : undefined}
                    chat={chatFor(part.key, index)}
                  />
                )}
                {aiImage && createInChat && (
                  // The post editor's: made in a new chat, its files back on this part by "Add to post".
                  <>
                    {(["image", "video"] as const).map((kind) => (
                      <CreateInChatButton
                        key={kind}
                        kind={kind}
                        text={() => part.content}
                        media={() => part.media}
                        attach={async (asset) => {
                          if (!ensurePostId) return
                          const target = await ensurePostId()
                          const media = await attachFromLibrary(target, asset.id, { placement: composer.placementFor(part.key) ?? undefined, sessionId: sessionId ?? undefined })
                          composer.appendMedia(part.key, [uploadedMediaToPostMedia(media)])
                          onMediaChanged?.()
                        }}
                        disabled={disabled || maxMedia - liveCount <= 0}
                        label={kind === "video"
                          ? formatMessage({ id: "composer.toolbar.ai_video", defaultMessage: "AI video" })
                          : formatMessage({ id: "composer.toolbar.ai_image", defaultMessage: "AI image" })}
                        labelClassName={PART_NARROW_LABEL}
                      />
                    ))}
                  </>
                )}
                {aiImage && !createInChat && (
                  // On its part as an upload is (`placementFor`).
                  <AiImageButton
                    source={aiImageSource}
                    ensurePostId={ensurePostId}
                    segmentId={aiSegmentId}
                    unplaced={placement?.unplaced}
                    postText={() => part.content}
                    freePlaces={maxMedia - liveCount}
                    disabled={disabled}
                    variant="ghost"
                    label={formatMessage({ id: "composer.toolbar.ai_image", defaultMessage: "AI image" })}
                    labelClassName={PART_NARROW_LABEL}
                    onGenerated={(media, replacedId) => {
                      if (replacedId) onStandIn?.(media.id, replacedId)
                      composer.appendMedia(part.key, [uploadedMediaToPostMedia(media)], replacedId)
                      onMediaChanged?.()
                    }}
                  />
                )}
                {aiImage && !createInChat && (
                  <AiVideoButton
                    source="thread_part"
                    ensurePostId={ensurePostId}
                    // A chat's part not saved yet names the post itself, which is part 1's.
                    postId={index === 0 || aiSegmentId ? postId : null}
                    segmentId={aiSegmentId}
                    unplaced={placement?.unplaced}
                    postText={() => part.content}
                    disabled={disabled || maxMedia - liveCount <= 0}
                    freePlaces={videoFreePlaces(maxMedia - liveCount, part.media, mediaTargets ?? [platform])}
                    label={formatMessage({ id: "composer.toolbar.ai_video", defaultMessage: "AI video" })}
                    labelClassName={PART_NARROW_LABEL}
                    onGenerated={(media, replacedId) => {
                      if (replacedId) onStandIn?.(media.id, replacedId)
                      composer.appendMedia(part.key, [uploadedMediaToPostMedia(media)], replacedId)
                      onMediaChanged?.()
                    }}
                  />
                )}
                {mediaShut && (
                  <>
                    <PartMediaMenu onFiles={ignore} mediaCount={liveCount} maxMedia={maxMedia} disabled tooltip={mediaShut} />
                    <AiImageButton
                      ensurePostId={noPost}
                      freePlaces={0}
                      disabled
                      tooltip={mediaShut}
                      onGenerated={ignore}
                      variant="ghost"
                      label={formatMessage({ id: "composer.toolbar.ai_image", defaultMessage: "AI image" })}
                      labelClassName={PART_NARROW_LABEL}
                    />
                  </>
                )}
                {(mediaEditable || mediaShut) && <PartBarDivider />}
                <PartFormatTools disabled={disabled} shortcuts={formatShortcuts} />
              </>
            )}
            counter={<PartCounter text={part.content} connectors={limitConnectors} platform={platform} />}
            rail={(
              <>
                {partControls && (!lone || onUnthread) && (
                  <>
                    <PartMoveButtons
                      part={index + 1}
                      isFirst={index === 0}
                      isLast={isLast}
                      disabled={disabled}
                      onMove={(dir) => composer.movePart(part.key, dir)}
                    />
                    <PartRemoveButton
                      label={removeLabel}
                      confirmTitle={formatMessage({ id: "composer.part.remove_title", defaultMessage: "Remove part {part}?" }, { part: index + 1 })}
                      confirmNote={mediaEditable ? undefined : formatMessage({ id: "composer.first_comment.remove_note", defaultMessage: "Its text goes too." })}
                      hasContent={!lone && !isEmpty}
                      disabled={disabled}
                      onRemove={() => composer.removePart(part.key)}
                    />
                  </>
                )}
                {delay}
              </>
            )}
          >
            <AutoTextarea
              value={part.content}
              onChange={(v) => composer.setContent(part.key, v)}
              placeholder={index === 0
                ? formatMessage({ id: "post_studio.thread.write_placeholder", defaultMessage: "Write your post..." })
                : formatMessage({ id: "post_studio.thread.add_part_placeholder", defaultMessage: "Add part {part}..." }, { part: index + 1 })}
              disabled={disabled}
              collapsed={collapsed}
              onFocus={() => setActiveKey(part.key)}
              onOverflowChange={(o) => reportOverflow(part.key, o)}
              mentionConnectionId={mentionConnectionId}
            />

            {showToggle && (
              <button
                type="button"
                onClick={() => toggleExpanded(part.key)}
                className="mt-1 text-sm text-spot-text hover:underline cursor-pointer bg-transparent border-none p-0 text-left"
              >
                {collapsed
                  ? formatMessage({ id: "posts.card.show_more", defaultMessage: "Show more" })
                  : formatMessage({ id: "posts.card.show_less", defaultMessage: "Show less" })}
              </button>
            )}

            {(part.media.length > 0 || uploads.length > 0) && (
              <div className="mt-2">
                <MediaGallery
                  media={part.media}
                  uploads={uploads}
                  onDelete={disabled || !mediaEditable ? undefined : (id) => { void composer.deleteMedia(part.key, id).then(onMediaChanged) }}
                  onReorder={disabled || !mediaEditable ? undefined : (ids) => { void composer.reorderMedia(part.key, ids).then(onMediaChanged) }}
                  onRetry={disabled || !mediaEditable ? undefined : (id) => composer.retryUpload(part.key, id)}
                  onCancel={disabled || !mediaEditable ? undefined : (id) => composer.cancelUpload(part.key, id)}
                  isEditable={!disabled && mediaEditable}
                  platform={mediaPlatform}
                  density={mediaPlatform === undefined ? undefined : "editor"}
                  onReupload={disabled || !mediaEditable ? undefined : (id) => pickReplacementMedia((files) => {
                    void composer.deleteMedia(part.key, id, true).then(() => composer.addFiles(part.key, files, id))
                  })}
                  restore={disabled || !mediaEditable ? undefined : {
                    postId,
                    ensurePostId,
                    sessionId,
                    placement,
                    onRestored: (media, expiredId) => {
                      composer.appendMedia(part.key, [uploadedMediaToPostMedia(media)])
                      onStandIn?.(media.id, expiredId)
                      void composer.deleteMedia(part.key, expiredId, true)
                    },
                  }}
                  renderBadge={altPlatforms && postId && mediaEditable && !disabled
                    ? (item) => item.mediaType === "image" ? (
                      <>
                        <MediaAltBadge
                          postId={postId}
                          media={item}
                          platforms={altPlatforms}
                          sessionId={sessionId}
                          onSaved={(saved) => { composer.updateMedia(saved); onMediaUpdated?.(saved) }}
                        />
                        {onPictureStaged && (
                          <MediaBackdropBadge item={item} onChanged={(next) => { composer.updateMedia(next); onPictureStaged(next) }} />
                        )}
                      </>
                    ) : null
                    : pictureBadge ? (item) => pictureBadge(item, composer.updateMedia) : undefined}
                />
              </div>
            )}
          </PartCard>
        )

        if (!avatarRail) {
          return (
            <div
              key={part.key}
              data-testid="thread-part"
              data-part-index={index}
              className={cn("relative", index > 0 && "pl-6")}
            >
              {index > 0 && <PartConnector last={isLast && !trailingConnector} />}
              {card}
            </div>
          )
        }

        return (
          <div
            key={part.key}
            data-testid="thread-part"
            data-part-index={index}
            className="relative flex gap-3"
          >
            {/* Avatar rail with connector line. Part 1's avatar/name live in the
                parent card header, so its rail is just the connector. */}
            <div className="flex w-9 shrink-0 flex-col items-center">
              {showIdentity && (
                <PlatformAvatar
                  platform={platform}
                  avatarUrl={userAvatarUrl}
                  username={userName}
                  size={36}
                  className="size-9"
                />
              )}
              {!isLast && <div className={cn("w-px flex-1 bg-border", showIdentity && "mt-1")} />}
            </div>
            <div className="min-w-0 flex-1 pb-3">{card}</div>
          </div>
        )
      })}
      {onCollapse && !alwaysExpanded && (
        <button
          type="button"
          onClick={onCollapse}
          className="tap-target mt-1 self-start pl-12 text-sm text-spot-text hover:underline cursor-pointer bg-transparent border-none p-0 text-left"
        >
          {formatMessage({ id: "post_studio.thread.show_less_posts", defaultMessage: "Show less posts" })}
        </button>
      )}
    </div>
  )
})

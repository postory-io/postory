"use client"

import { useEffect, useState } from "react"
import { Plus, Zap } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { MediaGallery } from "@/components/post/MediaGallery"
import { pickReplacementMedia } from "@/components/post/pickReplacementMedia"
import { MediaAltBadge } from "@/components/post/MediaAltBadge"
import { MediaBackdropBadge } from "@/components/post/MediaBackdropBadge"
import { MentionAutocomplete } from "@/components/mentions/MentionAutocomplete"
import { ReadOnlyFirstComment } from "@/components/post/AccountTabExtras"
import { chainsReplies } from "@/lib/deliveryPlanPreview"
import { ThreadComposer } from "@/components/post/ThreadComposer"
import { FirstCommentField } from "@/components/post/FirstCommentField"
import { usePlanGate } from "@/components/billing/plans/usePlanGate"
import { AutoPlugField } from "@/components/post/AutoPlugField"
import { AUTO_PLUG_DEFAULT } from "@/components/post/autoPlug"
import { ReplyTargetLine } from "@/components/post/ReplyTargetLine"
import { ComposerNetworkSettings } from "@/components/post/ComposerNetworkSettings"
import { ComposerChannelBar } from "@/components/post/ComposerChannelBar"
import { ComposerVersionTabs } from "@/components/post/ComposerVersionTabs"
import { AssistantResultBar } from "@/components/post/AssistantResultBar"
import { cn } from "@/lib/utils"
import { postTypes } from "@/lib/networkLimits"
import { ComposerToolbar } from "@/components/post/ComposerToolbar"
import { ComposerPostMediaTools, useComposerPostFiles } from "@/components/post/ComposerPostMediaTools"
import { PostChatResults, PostCreateInChatProvider } from "@/components/create/PostCreateInChat"
import { PartBarDivider, PartCard, PartCounter, PartFormatTools } from "@/components/post/PartCard"
import { liveMedia } from "@/hooks/media/mediaUploadItems"
import { ComposerLabelChips } from "@/components/post/ComposerLabels"
import { strictestTextLimit, platformDisplayName } from "@/components/post/sessionPostLimits"
import { useNetworks } from "@/contexts/NetworksContext"
import { useCapability } from "@/hooks/useCapability"
import { CapabilityGate } from "@/components/post/CapabilityGate"
import { OnePartNote } from "@/components/post/OnePartNote"
import { postsOnePart, takesPartOneOnly } from "@/lib/accountParts"
import type { ComposerView } from "@/components/post/composerContext"
import type { PostLabel } from "@/types/postLabel"
import type { PostMedia } from "@/types/post"

/**
 * The composer's left pane, top to bottom: the channels, the text per channel,
 * the editor — a card per part (one for a single post; a stored first comment
 * the last), then "+ Add post" / "+ Add comment" — the channel's network
 * settings (collapsed), and the toolbar with a count per channel.
 */
export function ComposerEditorPane({ c, labels }: { c: ComposerView; labels: PostLabel[] }) {
  const { formatMessage } = useIntl()
  // The limits are the network registry's: re-render when it arrives.
  useNetworks()
  const {
    planRowsFailed, retryPlanRows,
    newPostIsGhost, setHasPendingEdits, isThread, threadComposerRef, contentTextareaRef,
    threadUploads, setThreadMedia, draftPostId, threadEditorRevision, activeCopyTarget,
    assistantBusy, newPostMedia, newPostUploads, retryMediaUpload, cancelMediaUpload,
    deleteNewPostMedia, reorderNewPostMedia, ensureDraftPost, handleAddMedia,
    captureAssistantSelection, variantConnectors, versionedCopyIds, displayedContent,
    updateDisplayedContent, hasMultipleDeliveryTargets, composerConnector, avatarUrl, platform,
    activeComposerConnector, threadingAllowed, partMode, threadDisabledReason, activeThreadInitialParts, threadBlockedByGhost,
    threadSettingsTooltip, handleThreadChange, handleUnthread, handleAddPart, initialPost, sessionId,
    firstComment, setFirstComment, firstCommentDelaySeconds, setFirstCommentDelaySeconds,
    effectivePartsFor, appendLibraryMedia, updateComposerMedia, stageMediaPicture, canonicalParts, commentOverrides,
    hasTargetPlatform, targetConnectors, sharedTextUnused, autoPlug, setAutoPlug,
    composerMaxVideos, mediaIsUploading, threadMedia, threadInitialParts,
  } = c
  // A first comment cleared while being edited keeps its card until removed.
  // A file dropped or pasted on the single post's card takes its Upload's path.
  const postFiles = useComposerPostFiles(c)
  const [commentOpen, setCommentOpen] = useState(false)
  const [autoPlugOpen, setAutoPlugOpen] = useState(false)
  const { openUpgrade } = usePlanGate()
  const [liveThreadLengths, setLiveThreadLengths] = useState<{
    target: string
    source: typeof activeThreadInitialParts
    texts: string[]
  } | null>(null)

  // A channel's tab shows the shared text until the user asks for its own.
  const inherited = activeCopyTarget !== "shared" && !versionedCopyIds.has(activeCopyTarget)
  const inheritedMedia = new Map<string, PostMedia>(
    [...newPostMedia, ...threadMedia, ...threadInitialParts.flatMap((part) => part.media)].map((item) => [item.id, item]),
  )
  // Part 1 is built from the single post's files as they are: one still
  // uploading would land on no part, so Add to thread waits.
  const singleUploadRunning = !isThread && mediaIsUploading
  const altPlatforms = [...new Set(variantConnectors.map((connector) => connector.platform))]
  const mentionConnectionId = activeCopyTarget !== "shared" ? activeCopyTarget : variantConnectors[0]?.id ?? null
  const mediaPostId = draftPostId ?? initialPost?.id ?? null
  const sharedForMany = hasMultipleDeliveryTargets && activeCopyTarget === "shared"
  // The media under the text take its channel's layout, as the preview does: an
  // account's tab its network; the shared tab its one network, several X's.
  const sharedNetworks = altPlatforms.length > 0 ? altPlatforms : [platform ?? initialPost?.socialConnectionPlatform].filter(Boolean)
  const mediaPlatform = activeCopyTarget !== "shared"
    ? activeComposerConnector?.platform ?? null
    : sharedNetworks.length === 1 ? sharedNetworks[0] ?? null : null
  // Past what the strictest destination accepts (or, with none ticked, this
  // post's own network — a legacy card): the editor says by how much; the
  // counters name each channel's own count.
  const knownPlatform = activeComposerConnector?.platform ?? platform ?? initialPost?.socialConnectionPlatform ?? null
  const recipients = hasTargetPlatform ? targetConnectors
    : [activeComposerConnector ?? (knownPlatform ? { platform: knownPlatform } : undefined)]
  // Every destination's post carries its own title (a YouTube video): the text is its description.
  const textIsDescription = recipients.length > 0 && recipients.every((target) => Boolean(target?.platform && postTypes(target.platform).some((type) => type.title_field)))
  const partTexts = isThread
    ? (liveThreadLengths?.target === activeCopyTarget && liveThreadLengths.source === activeThreadInitialParts
      ? liveThreadLengths.texts
      : activeThreadInitialParts?.map((part) => part.content) ?? [])
    : [displayedContent]
  const measure = sharedTextUnused ? null : strictestTextLimit(recipients, partTexts)
  // Each card counts against its tab's destinations: an account's tab that
  // account, the shared tab every ticked one (the tightest).
  const counterConnectors = sharedTextUnused ? []
    : (activeCopyTarget !== "shared" && activeComposerConnector ? [activeComposerConnector] : recipients)
      .filter((connector): connector is NonNullable<typeof connector> => !!connector)
  // A YouTube description takes links as plain URLs (it has no link markup); YouTube links them itself.
  const youtubeDescription = counterConnectors.some((connector) => connector.platform === "youtube")
  const singleMediaCount = liveMedia(newPostMedia).length + newPostUploads.filter((u) => u.status !== "error").length
  const overLimitNote = measure && measure.count > measure.limit
    ? formatMessage({ id: "post_studio.composer.over_limit", defaultMessage: "{platform} posts can be up to {limit} characters. Trim {count, plural, one {# character} other {# characters}} before publishing or scheduling." }, {
      platform: platformDisplayName(measure.platform), limit: measure.limit, count: measure.count - measure.limit,
    })
    : null
  const chainTargets = variantConnectors.length > 0
    ? variantConnectors.filter((connector) => chainsReplies(connector.platform))
    : []
  const showFirstComment = activeCopyTarget === "shared" && !newPostIsGhost
  // The first comment goes to the accounts whose network takes one (the
  // registry's first_comment): off when none does, a note naming the rest.
  const commentConnectors = variantConnectors.length > 0 ? variantConnectors : composerConnector ? [composerConnector] : []
  const commentGate = useCapability(commentConnectors, "first_comment")
  // Auto-plug: beside the first comment, for the networks
  // that take its reply or repost; never on a ghost, a reply or a Studio card.
  const plugRuns = initialPost?.autoPlugRuns ?? []
  const showAutoPlug = showFirstComment && !sessionId && !initialPost?.replyTo
  const plugReplyGate = useCapability(commentConnectors, "auto_plug_reply")
  const plugRepostGate = useCapability(commentConnectors, "auto_plug_repost")
  const plugBlocked = !plugReplyGate.allowed && !plugRepostGate.allowed
  const plugShown = showAutoPlug && (autoPlugOpen || !!autoPlug || plugRuns.length > 0)
  // The shared text itself in parts — not only an account's own version (X's,
  // after "Move link to a reply"), which keeps `isThread` on.
  const sharedMultipart = isThread && canonicalParts().length > 1
  // Its one part's arrows and "Convert to single post" would do nothing there
  // while an account's version keeps the thread on: hidden (qa round 3).
  const sharedPartControls = activeCopyTarget !== "shared" || sharedMultipart
    || !variantConnectors.some((connector) => effectivePartsFor(connector.id).length > 1)
  // Shared parts on All channels while a channel posts one part: it goes out
  // with part 1 alone until it has its own version, said once.
  const onePartChannels = sharedMultipart && hasMultipleDeliveryTargets
    ? variantConnectors.filter((connector) => takesPartOneOnly(canonicalParts().length, versionedCopyIds.has(connector.id), connector.platform))
    : []
  // The gates fully closed for every selected channel, in the order of the controls.
  const closedReasons = [
    !threadingAllowed && !threadBlockedByGhost ? threadDisabledReason : null,
    showAutoPlug && !plugShown && plugBlocked ? plugReplyGate.reason : null,
  ].filter((reason): reason is string => !!reason)
  // A channel's tab that shows the shared thread's part 1 alone (`effectivePartsFor`): it says why.
  const inheritedOnePart = inherited && sharedMultipart && postsOnePart(activeComposerConnector?.platform)
  const commentCardShown = showFirstComment && (!!firstComment || commentOpen)
  // Opened by a card's "Add post / comment" (`initialStep`): that button's own
  // click, once the post has filled the editor and its channels are ticked (the
  // plan read: they decide thread or comment), the cursor in the new part.
  const addPartBlocked = !threadingAllowed || threadBlockedByGhost || assistantBusy || singleUploadRunning
  const hydrated = (!initialPost || draftPostId === initialPost.id) && c.planResolved
  const addPartFirst = c.initialStep === "add_part" && hydrated && !inherited && !addPartBlocked
  // A new part takes the cursor, unless the user went elsewhere before it mounted.
  const addPartAndFocus = () => {
    const pane = document.querySelector("[data-testid='composer-editor-pane']")
    const before = pane?.querySelectorAll("[data-testid='thread-part']").length ?? 0
    const from = document.activeElement
    handleAddPart()
    // The new part mounts a frame or two later (a single post remounts as a thread).
    let tries = 0
    const focusNew = () => {
      const now = document.activeElement
      // The dialog itself holds the focus when the focused field was unmounted.
      if (now && now !== from && !now.contains(pane)) return
      const parts = pane?.querySelectorAll<HTMLElement>("[data-testid='thread-part']") ?? []
      if (parts.length > before) parts[parts.length - 1].querySelector("textarea")?.focus()
      else if (tries++ < 20) requestAnimationFrame(focusNew)
    }
    requestAnimationFrame(focusNew)
  }
  useEffect(() => {
    if (!addPartFirst) return
    const frame = requestAnimationFrame(() => {
      if (!c.takeInitialStep("add_part")) return
      addPartAndFocus()
    })
    return () => cancelAnimationFrame(frame)
    // Once, when the editor is ready: the handlers' later identities never re-run it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [addPartFirst])
  const readOnlyCommentShown = activeCopyTarget !== "shared" && !newPostIsGhost
    && chainsReplies(activeComposerConnector?.platform) && chainTargets.length > 0
    && !!(commentOverrides[activeCopyTarget] ?? firstComment).trim()
  const pickedPart = c.assistantOpen ? c.assistantPart : null
  const imageBadges = (item: PostMedia) => mediaPostId && item.mediaType === "image" ? (
    <>
      <MediaAltBadge
        postId={mediaPostId}
        media={item}
        platforms={altPlatforms}
        sessionId={sessionId}
        onSaved={updateComposerMedia}
      />
      {/* The post's own picture, so where its files are changed: the shared tab, and not while the assistant works. */}
      {activeCopyTarget === "shared" && !assistantBusy && <MediaBackdropBadge item={item} onChanged={stageMediaPicture} />}
    </>
  ) : null

  return (
    // AI image / AI video open a new chat; what it makes comes back here by "Add to post".
    <PostCreateInChatProvider>
    <div className="flex w-full min-w-0 flex-1 flex-col gap-3 lg:min-h-0" data-testid="composer-editor-pane">
      <div className="flex shrink-0 flex-col gap-3">
        <ComposerChannelBar c={c} />
        {planRowsFailed && (
          <p role="alert" data-testid="composer-plan-failed" className="text-xs text-block-text">
            {formatMessage({ id: "composer.plan.read_failed", defaultMessage: "Couldn't load this post's deliveries, so it can't be scheduled or sent yet." })}{" "}
            <button type="button" onClick={retryPlanRows} className="cursor-pointer font-medium underline underline-offset-2">
              {formatMessage({ id: "composer.plan.retry", defaultMessage: "Try again" })}
            </button>
          </p>
        )}
        <ComposerVersionTabs c={c} />
        <AssistantResultBar c={c} />
        <PostChatResults />
      </div>

      {/* An assistant edit under review is outlined until it is kept or undone.
          A size container on desktop: the media under the text cap to its height (EDITOR_CAP). */}
      <div className={cn(
        "flex-1 pb-2 lg:min-h-0 lg:overflow-y-auto lg:[container-type:size]",
        c.assistantReviewIndex >= 0 && "rounded-lg px-2 pt-2 ring-1 ring-inset ring-spot-text/40",
      )}>
        {/* Read-only: a reply target is attached by an AI app over MCP; the
            composer only states that this draft answers someone. */}
        <ReplyTargetLine replyTo={initialPost?.replyTo} className="mb-2" />
        {inherited ? (
          <div
            data-testid="composer-inherited-text"
            className="flex flex-col gap-3 whitespace-pre-wrap break-words rounded-lg bg-muted/40 p-3 text-md leading-relaxed text-muted-foreground"
          >
            {effectivePartsFor(activeCopyTarget).map((part, index) => {
              // Its part's files, read-only, as the channel posts them (a one-part network: part 1's alone).
              const files = (part.mediaIds ?? []).map((id) => inheritedMedia.get(id)).filter((item): item is PostMedia => !!item)
              return (
                <div key={index} className={cn("flex flex-col gap-2", pickedPart === index + 1 && "rounded-md ring-1 ring-spot-text ring-offset-4 ring-offset-card")}>
                  <p>{part.content || "—"}</p>
                  {files.length > 0 && <MediaGallery media={files} isEditable={false} platform={activeComposerConnector?.platform} />}
                </div>
              )
            })}
          </div>
        ) : isThread ? (
          <ThreadComposer
            key={`${activeCopyTarget}:${threadEditorRevision}`}
            ref={threadComposerRef}
            postId={draftPostId}
            sessionId={sessionId}
            platform={activeComposerConnector?.platform ?? platform}
            // Media belongs to the shared parts. Every selected account limits
            // uploads there; account tabs show those attachments read-only.
            mediaCap={c.composerMaxMedia}
            mediaTargets={c.composerMediaTargets}
            // Its videos as the plain post's uploader takes them: the widest
            // ticked network's (an Instagram carousel's 20); each account's
            // check names the one that takes fewer.
            maxVideos={composerMaxVideos}
            // The shared text of a multi-channel post is no one account's:
            // its later parts carry no handle, only their number.
            userName={sharedForMany ? null : activeComposerConnector?.platform_username}
            userAvatarUrl={sharedForMany ? null : activeComposerConnector?.platform_avatar_url ?? avatarUrl}
            verifiedType={sharedForMany ? null : activeComposerConnector?.verified_type}
            initialParts={activeThreadInitialParts}
            onChange={(parts) => {
              setLiveThreadLengths({
                target: activeCopyTarget,
                source: activeThreadInitialParts,
                texts: parts.map((part) => part.content),
              })
              handleThreadChange(parts)
            }}
            onMediaChange={activeCopyTarget === "shared" ? setThreadMedia : undefined}
            onMediaUpdated={updateComposerMedia}
            onPictureStaged={activeCopyTarget === "shared" && !assistantBusy ? stageMediaPicture : undefined}
            // The shared parts' uploads outlive this editor: a tab switch
            // mid-upload lands the file in its part.
            uploads={activeCopyTarget === "shared" ? threadUploads : undefined}
            onUnthread={handleUnthread}
            partControls={sharedPartControls}
            onStandIn={c.noteMediaStandIn}
            deferMediaRemoval={c.deferMediaRemoval}
            deferMediaReorder={c.deferMediaReorder}
            aiImageSource="post_editor"
            ensurePostId={ensureDraftPost}
            mediaEditable={activeCopyTarget === "shared" && !c.setMode}
            mediaSharedReason={c.setMode ? undefined : formatMessage({ id: "composer.toolbar.media_shared", defaultMessage: "Media is shared by every channel: add it under All channels" })}
            mediaPlatform={mediaPlatform}
            mentionConnectionId={mentionConnectionId}
            altPlatforms={altPlatforms}
            libraryEnabled
            chatPhotos={c.chatPostId && activeCopyTarget === "shared" ? {
              postId: c.chatPostId,
              inWindow: true,
              attach: async (photo, { placement, land }) => {
                const added = await c.attachChatPhoto(photo, placement)
                if (added) land([added], added.id)
                return !!added
              },
            } : undefined}
            // Shut while the assistant works, as the single post's field is: its answer
            // takes the place of every part (and no file starts on one).
            disabled={assistantBusy}
            showDelays={activeCopyTarget === "shared"}
            readOnlyDelays={activeCopyTarget !== "shared"
              ? canonicalParts().map((part) => part.delaySeconds ?? null)
              : undefined}
            // Cards on the pane's edge, a line from part 1 to each later one
            // (and on to the first comment's card under them).
            avatarRail={false}
            trailingConnector={commentCardShown || readOnlyCommentShown}
            counterConnectors={counterConnectors}
            formatShortcuts
            pickedPart={pickedPart}
            className="pt-1"
          />
        ) : (
          <>
            <PartCard
              data-testid="composer-post-card"
              onFiles={postFiles.mediaBlocked || c.setMode ? undefined : postFiles.addFiles}
              tools={(
                <>
                  {/* A Set keeps no media. */}
                  {!c.setMode && <><ComposerPostMediaTools c={c} /><PartBarDivider /></>}
                  <PartFormatTools disabled={assistantBusy} shortcuts />
                </>
              )}
              counter={<PartCounter text={displayedContent} connectors={counterConnectors} platform={knownPlatform} />}
            >
              {/* Where the text is a video's or pin's description (YouTube, Pinterest), the field says so. */}
              {textIsDescription && (
                <p data-testid="composer-description-label" className="mb-1 text-[12px] font-medium uppercase tracking-wide text-muted-foreground">
                  {formatMessage({ id: "composer.editor.description_label", defaultMessage: "Description" })}
                </p>
              )}
              <Textarea
                ref={contentTextareaRef}
                data-composer-editor="single"
                value={displayedContent}
                // Height is NOT set here: the layout effect owns sizing for every
                // source of content (typing, an assistant rewrite, a tab change).
                onChange={(e) => updateDisplayedContent(e.target.value)}
                onSelect={captureAssistantSelection}
                aria-invalid={!!overLimitNote}
                aria-describedby={overLimitNote ? "composer-char-limit-warning" : undefined}
                disabled={assistantBusy}
                placeholder={textIsDescription
                  ? formatMessage({ id: "composer.editor.description_placeholder", defaultMessage: "Write the description..." })
                  : formatMessage({ id: "post_studio.thread.write_placeholder", defaultMessage: "Write your post..." })}
                // With media under it the field starts at three lines, so a laptop's pane shows the media whole.
                className={cn(newPostMedia.length > 0 || newPostUploads.length > 0 ? "min-h-20" : "min-h-[140px]", "field-sizing-content resize-none overflow-hidden rounded-none border-0 bg-transparent p-0 text-md md:text-md leading-relaxed shadow-none focus-visible:ring-0 disabled:cursor-not-allowed disabled:bg-transparent disabled:opacity-60 dark:bg-transparent")}
                autoFocus
              />
              <MentionAutocomplete
                textareaRef={contentTextareaRef}
                connectionId={mentionConnectionId}
                disabled={assistantBusy}
              />
              {youtubeDescription && (
                <p data-testid="composer-youtube-links-hint" className="mt-1 text-xs leading-snug text-muted-foreground">
                  {formatMessage({ id: "composer.editor.youtube_links_hint", defaultMessage: "Paste links as full URLs (https://…) — YouTube makes them clickable. Links in Shorts descriptions aren't clickable." })}
                </p>
              )}
              {overLimitNote && (
                <p id="composer-char-limit-warning" role="status" className="text-sm text-block-text">{overLimitNote}</p>
              )}
              {(newPostMedia.length > 0 || newPostUploads.length > 0) && (
                <div className="mt-2">
                  <MediaGallery
                    media={newPostMedia}
                    uploads={newPostUploads}
                    onDelete={activeCopyTarget === "shared" ? (id) => {
                      setHasPendingEdits(true)
                      deleteNewPostMedia(id)
                    } : undefined}
                    onReorder={activeCopyTarget === "shared" ? (ids) => {
                      setHasPendingEdits(true)
                      reorderNewPostMedia(ids)
                    } : undefined}
                    // Retry, re-upload and restore start a file: none while the assistant works.
                    onRetry={assistantBusy ? undefined : retryMediaUpload}
                    onCancel={cancelMediaUpload}
                    // An expired file blocks scheduling (media_unavailable): replace, restore or remove it.
                    onReupload={assistantBusy ? undefined : (id) => pickReplacementMedia((files) => {
                      void deleteNewPostMedia(id, true).then(() => handleAddMedia(files, id))
                    })}
                    restore={assistantBusy ? undefined : {
                      postId: mediaPostId,
                      ensurePostId: ensureDraftPost,
                      sessionId,
                      onRestored: (media, id) => {
                        appendLibraryMedia([media])
                        c.noteMediaStandIn(media.id, id)
                        void deleteNewPostMedia(id, true)
                      },
                    }}
                    isEditable={activeCopyTarget === "shared"}
                    renderBadge={imageBadges}
                    platform={mediaPlatform}
                    density="editor"
                  />
                </div>
              )}
            </PartCard>
            {/* The media count's reason, said even before there is text (the issues list waits for text). */}
            {singleMediaCount > c.composerMaxMedia && (
              <p role="status" data-testid="composer-media-over" className="mt-1.5 text-xs text-block-text">
                {formatMessage(
                  { id: "composer.toolbar.media_over", defaultMessage: "The ticked channels take up to {max, plural, one {# file} other {# files}} — remove {extra}." },
                  { max: c.composerMaxMedia, extra: singleMediaCount - c.composerMaxMedia },
                )}
              </p>
            )}
          </>
        )}

        {/* A stored first comment: the last card, a reply to part 1. */}
        {showFirstComment && (
          <FirstCommentField
            value={firstComment}
            onChange={setFirstComment}
            delaySeconds={firstCommentDelaySeconds}
            onDelayChange={setFirstCommentDelaySeconds}
            connectors={commentConnectors}
            disabled={assistantBusy}
            gate={commentGate}
            kept={commentOpen}
            onKeptChange={setCommentOpen}
          />
        )}
        {readOnlyCommentShown && (
          <ReadOnlyFirstComment
            text={commentOverrides[activeCopyTarget] ?? firstComment}
            delaySeconds={firstCommentDelaySeconds}
          />
        )}

        {isThread && !inherited && overLimitNote && (
          <p role="status" className="mt-2 text-sm text-block-text">{overLimitNote}</p>
        )}
        {!inherited && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {/* One add under the cards, its words the networks' (partMode): a
                thread's next post, or a comment under a Facebook or Instagram post.
                Shown for every network; one with no threads (catalog thread_mode none) disables it and says why. */}
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="inline-flex">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    data-testid="composer-add-part"
                    onClick={addPartAndFocus}
                    disabled={addPartBlocked}
                    aria-describedby={threadDisabledReason ? "composer-add-part-reason" : undefined}
                    className="h-8 gap-1.5 px-2.5 text-xs"
                  >
                    <Plus className="size-3.5" />
                    {partMode === "comment"
                      ? formatMessage({ id: "composer.editor.add_comment_part", defaultMessage: "Add comment" })
                      : partMode === "mixed"
                        ? formatMessage({ id: "composer.editor.add_post_or_comment", defaultMessage: "Add comment / post" })
                        : formatMessage({ id: "composer.editor.add_to_thread", defaultMessage: "Add post to thread" })}
                  </Button>
                  {threadDisabledReason && <span id="composer-add-part-reason" className="sr-only">{threadDisabledReason}</span>}
                </span>
              </TooltipTrigger>
              <TooltipContent>
                {threadDisabledReason
                  ?? (singleUploadRunning
                    ? formatMessage({ id: "composer.toast.wait_uploads", defaultMessage: "Wait for media uploads to finish." })
                    : null)
                  ?? (threadBlockedByGhost
                    ? threadSettingsTooltip
                    : partMode === "comment"
                      ? formatMessage({ id: "composer.editor.add_comment_part_hint", defaultMessage: "Add a part that goes out as a comment under the post" })
                      : partMode === "mixed"
                        ? formatMessage({ id: "composer.editor.add_post_or_comment_hint", defaultMessage: "Add a part: the next post of the thread where a network threads, a comment under the post where it comments" })
                      : formatMessage({ id: "composer.editor.add_to_thread_hint", defaultMessage: "Add another post under this one" }))}
              </TooltipContent>
            </Tooltip>
            {showAutoPlug && !plugShown && (
              <CapabilityGate blocked={plugBlocked} reason={plugReplyGate.reason} reasonId="auto-plug-reason">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  data-testid="auto-plug-add"
                  onClick={() => {
                    if (openUpgrade("auto_plugs")) return
                    setAutoPlugOpen(true)
                    setAutoPlug(AUTO_PLUG_DEFAULT)
                    // On a phone the block opens under the fold.
                    requestAnimationFrame(() => document.querySelector("[data-testid='auto-plug']")?.scrollIntoView?.({ block: "nearest" }))
                  }}
                  disabled={assistantBusy || plugBlocked}
                  aria-describedby={plugBlocked && plugReplyGate.reason ? "auto-plug-reason" : undefined}
                  className="h-8 gap-1.5 px-2.5 text-xs"
                >
                  <Zap className="size-3.5" />
                  {formatMessage({ id: "auto_plug.title", defaultMessage: "Auto-plug" })}
                </Button>
              </CapabilityGate>
            )}
          </div>
        )}
        {/* A control a network refuses says why in plain sight too: a disabled
            button takes no focus or tap, so its tooltip is hover-only. Screen
            readers get it from the control's aria-describedby. */}
        {!inherited && closedReasons.length > 0 && (
          <p data-testid="composer-closed-reasons" aria-hidden="true" className="mt-1.5 text-xs text-muted-foreground">
            {closedReasons.map((reason) => <span key={reason} className="block">{reason}</span>)}
          </p>
        )}
        {activeCopyTarget === "shared" && onePartChannels.length > 0 && threadingAllowed && (
          <OnePartNote shared platforms={onePartChannels.map((connector) => connector.platform)} className="mt-2" />
        )}
        {inheritedOnePart && activeComposerConnector && (
          <OnePartNote platforms={[activeComposerConnector.platform]} className="mt-2" />
        )}
        {plugShown && (
          <AutoPlugField
            key={initialPost?.id ?? "new"}
            value={autoPlug}
            onChange={setAutoPlug}
            connectors={commentConnectors}
            runs={plugRuns}
            postId={initialPost?.id ?? null}
            replyGate={plugReplyGate}
            repostGate={plugRepostGate}
            disabled={assistantBusy}
            onClose={() => setAutoPlugOpen(false)}
          />
        )}
        {!sessionId && labels.length > 0 && <div className="mt-3"><ComposerLabelChips labels={labels} /></div>}
        {/* The channel's network settings (topic, community, reply controls…):
            one collapsed block under the text, never above it.
            They scroll with the text: opened, a long form left it no height. */}
        <div className="mt-3">
          <ComposerNetworkSettings c={c} />
        </div>
      </div>

      <ComposerToolbar c={c} />
    </div>
    </PostCreateInChatProvider>
  )
}

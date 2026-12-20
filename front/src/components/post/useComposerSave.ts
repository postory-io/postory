import { useEffect, useRef } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { versionPayload } from "@/components/post/composerVersionPayload"
import { autoPlugToSave } from "@/components/post/autoPlug"
import { blankRootAllowed } from "@/components/post/composerTextIssue"
import { useRouter } from "next/navigation"
import { sameScheduleInstant, scheduleToIso } from "@/components/post/composerScheduleDiff"
import { isSendableVariantId, scopeForVariantPayload } from "@/components/post/composerVariantScope"
import { createPost, updatePost, duplicatePost, getPost, type PostPartsExtras } from "@/services/posts"
import { deleteMedia, reorderMedia } from "@/services/media"
import { ApiError } from "@/services/apiError"
import { containsLink } from "@/lib/xLinks"
import { useXLinkPriceAcknowledgement } from "@/components/post/useXLinkPriceAcknowledgement"
import { isOnPostsList, openPostsList } from "@/lib/postsListUrl"
import {
  composerErrorText, isPostChangedElsewhere, isServerFailure, MediaEditsNotSavedError, postChangedText,
  saveFailedKeepTextText, scheduleChangedText, scheduleFailedRetryText,
} from "@/components/post/composerApiMessage"
import type { Post, PartInput } from "@/types/post"
import type { ComposerValidationStage } from "@/components/post/composerContext"

export function useComposerSave(ctx: ComposerValidationStage) {
  const {
    onOpenChange, connectors, onPostCreated, initialPost, onApplyContent, newPostContent, sessionId,
    setIsCreating, newPostConnectionId, newPostTopicTag, newPostCommunityId,
    newPostShareWithFollowers, newPostIsGhost, isThread, threadPartsRef, serverIsThreadRef,
    setDraftPostId, draftPostIdRef, setXLinkBlockOpen, contentOverrides, partsOverrides,
    connectionPlatformSettingsPayload, selectedScheduleAccounts, schedules, eventDate, newPostMedia,
    mediaIsUploading, mediaHasUploadErrors, resetState, contentValid,
    firstComment, firstCommentDelaySeconds, autoPlug, commentOverrides, variantConnectionIds,
    heldPostAccounts, membershipEdited, planResolved, ensureDraftPostPromiseRef, setContentOverrides,
    setPartsOverrides, setVersionBases, pendingMediaRemovalsRef, setSavedPost,
  } = ctx
  const intl = useIntl()
  const router = useRouter()

  // What the server holds of the post's per-account settings: the last write
  // that succeeded in this opening, else the post as it opened. A clear (of a
  // version, of a first comment) is against it — a version an earlier save
  // wrote, before a later step failed, is still cleared.
  const persistedRef = useRef<Post | null>(null)
  /** The saved post this opening wrote (never a Studio card's shadow): `useComposerLiveSync` tells the rest once it closes. */
  const wroteRef = useRef<string | null>(null)
  useEffect(() => { persistedRef.current = null }, [initialPost])
  const persistedSettings = () => persistedRef.current?.perConnectionSettings ?? initialPost?.perConnectionSettings
  // The copy this opening edits: the last save's answer,
  // else the post as it opened. The save sends it, so a tab left open on an
  // older copy is refused instead of overwriting a newer one. None for a draft
  // this opening created (nothing else has it yet).
  const editedFromVersion = (): string | undefined => {
    const base = persistedRef.current ?? initialPost
    return base && base.id === draftPostIdRef.current ? base.editVersion : undefined
  }
  // The date a save writes: only one this opening changed.
  // A date still the one the post opened on is left out, so a tab left open
  // never moves the post back from where another tab, the board or an AI app
  // put it since; the date the user picks here is theirs and is sent. Not a
  // precondition (expect_event_date): a cancel or delete of a delivery inside
  // this composer moves the date on the server too, and its next save would be
  // refused.
  const changedEventDate = (iso: string | undefined): string | undefined => {
    if (!iso || !initialPost || initialPost.id !== draftPostIdRef.current) return iso
    return sameScheduleInstant(iso, initialPost.eventDate) ? undefined : iso
  }

  /* ─── Submit handlers ─── */

  // Not a thread in the composer, but the stored row may still be one — send an
  // explicit single part so the server clears is_thread + its segments.
  const collapsedParts = (): PartInput[] | undefined =>
    serverIsThreadRef.current
      ? [{ content: newPostContent.trim(), mediaIds: newPostMedia.map((item) => item.id) }]
      : undefined

  const buildSubmitParts = (): PartInput[] | undefined => {
    return isThread
      ? threadPartsRef.current.filter(
          (p) => p.content.trim().length > 0 || p.mediaIds.length > 0,
        )
      : collapsedParts()
  }

  const priceTargetIds = [...variantConnectionIds].filter((id) => ctx.selectedPublishAccounts.has(id) || ctx.scheduleModeForAccount(id) !== "reminder")
  const xLinkPrice = useXLinkPriceAcknowledgement({
    enabled: ctx.open,
    eligibleIds: initialPost?.replyTo ? [] : priceTargetIds.filter((id) =>
      connectors.find((connector) => connector.id === id)?.platform === "x"
      && containsLink(ctx.effectivePartsFor(id)[0]?.content)),
    targetCount: priceTargetIds.length,
    setOpen: setXLinkBlockOpen,
  })
  // Existing submit callers share the current price acknowledgement; a root URL
  // is valid content once its price was accepted. Saving a draft stays free.
  const xLinkViolation = (): boolean => xLinkPrice.needsAcknowledgement()
  const xLinkViolationForIds = (ids: string[]): boolean => ids.some((id) => priceTargetIds.includes(id)) && xLinkPrice.needsAcknowledgement()

  // The first comment, each account's own comment and every selected account
  // (marked on the draft so a reopen selects them all).
  const buildExtras = (): PostPartsExtras => {
    const overrides: Record<string, string | null> = {}
    for (const [id, value] of Object.entries(commentOverrides)) {
      if (isSendableVariantId(id, connectors)) overrides[id] = value
    }
    for (const [id, settings] of Object.entries(persistedSettings() ?? {})) {
      if (typeof settings.commentOverride !== "string") continue
      if (commentOverrides[id] === undefined && isSendableVariantId(id, connectors)) overrides[id] = null
    }
    // The post's accounts: the ticked ones and those held outside this edit's
    // deliveries (one Publish now leaves out, one already delivered directly).
    const selected = [...new Set([...variantConnectionIds, ...heldPostAccounts])]
    const targets = [
      ...(newPostConnectionId && selected.includes(newPostConnectionId) ? [newPostConnectionId] : []),
      ...selected.filter((id) => id !== newPostConnectionId),
    ].filter((id) => isSendableVariantId(id, connectors))
    return {
      firstComment: firstComment.trim(),
      firstCommentDelaySeconds,
      connectionCommentOverrides: overrides,
      // The Auto-plug goes with the post until a delivery went out with it;
      // then its own field saves it (`AutoPlugField`, `updateAutoPlug`).
      ...(initialPost?.autoPlugRuns?.length ? {} : { autoPlug: autoPlugToSave(autoPlug) }),
      // Before the post's rows and accounts are read the selection is not its
      // accounts yet: they stay as they are (an empty list would clear them).
      ...(planResolved ? { targetConnectionIds: targets } : {}),
    }
  }

  const writeContent = async (useScheduleAsEventDate: boolean): Promise<Post> => {
    // Ghost posts are single-part by definition — never persist thread parts
    // (but a stored thread still has to be collapsed back to one part).
    const submitParts = newPostIsGhost ? collapsedParts() : buildSubmitParts()
    const part1Content =
      submitParts && submitParts.length > 0
        ? submitParts[0].content
        : newPostContent.trim()
    // Guard a cleared input: an invalid date sends `undefined` (create → server
    // defaults to now(); update → leaves the stored value untouched).
    const eventDateParsed = new Date(`${eventDate.date}T${eventDate.time}:00`)
    let eventDateIso = isNaN(eventDateParsed.getTime())
      ? undefined
      : eventDateParsed.toISOString()

    // When scheduling, the schedule/reminder time *is* the event date — the
    // event picker is hidden in this mode, so derive the timeline anchor from
    // the schedule (primary account if selected, else the earliest row) to keep
    // them in sync instead of persisting a stale, separately-edited value.
    if (useScheduleAsEventDate && selectedScheduleAccounts.size > 0) {
      const primaryHasRow =
        newPostConnectionId &&
        selectedScheduleAccounts.has(newPostConnectionId) &&
        schedules[newPostConnectionId]?.date &&
        schedules[newPostConnectionId]?.time
      if (primaryHasRow) {
        const iso = scheduleToIso(schedules[newPostConnectionId!])
        if (iso) eventDateIso = iso
      } else {
        const isos = Array.from(selectedScheduleAccounts)
          .map((id) => schedules[id])
          .filter((s) => s?.date && s?.time)
          .map((s) => scheduleToIso(s))
          .filter((iso): iso is string => iso !== null)
          .sort()
        if (isos.length > 0) eventDateIso = isos[0]
      }
    }

    // A draft a tag or a media upload is creating right now is this post: wait
    // for it and update it, never create a second one beside it.
    if (!draftPostIdRef.current && ensureDraftPostPromiseRef.current) {
      await ensureDraftPostPromiseRef.current.catch(() => null)
    }

    if (sessionId && onApplyContent && draftPostIdRef.current) {
      // Studio's session post PUT synchronizes its shadow under one edit lease.
      // Updating the shadow first and the card second could lose the edit when
      // generation starts between those requests.
      await onApplyContent(part1Content, submitParts ?? null, contentOverrides, partsOverrides, {
        topicTag: newPostTopicTag,
        communityId: newPostCommunityId,
        shareWithFollowers: newPostShareWithFollowers,
        isGhost: newPostIsGhost,
        ...(newPostConnectionId ? { socialConnectionId: newPostConnectionId } : {}),
        connectionPlatformSettings: connectionPlatformSettingsPayload,
        eventDate: eventDateIso,
        ...(membershipEdited ? { targetConnectionIds: buildExtras().targetConnectionIds } : {}),
        connectors,
      })
      // The first comment is the card's saved draft's own field (the session PUT
      // carries the parts' waits, not it); the card's Queue and Publish now
      // re-save that draft in place and keep it. Its accounts are the session's.
      const { firstComment: comment, firstCommentDelaySeconds: delay, connectionCommentOverrides: own } = buildExtras()
      if (comment !== (initialPost?.firstComment ?? "").trim()
        || delay !== (initialPost?.firstCommentDelaySeconds ?? null) || Object.keys(own ?? {}).length > 0) {
        await updatePost(draftPostIdRef.current, {
          firstComment: comment, firstCommentDelaySeconds: delay, connectionCommentOverrides: own,
        })
      }
      const updated = await getPost(draftPostIdRef.current)
      serverIsThreadRef.current = updated.isThread
      return updated
    }
    if (draftPostIdRef.current) {
      // Strict here, unlike hydration: a user who disconnected EVERY account
      // has an empty list for real, and naming a dead id 400s the whole save.
      // An empty map is a no-op server-side, so nothing is wiped.
      const {
        connectionContentOverrides: overridePayload, connectionPartsOverrides: partsOverridePayload,
      } = versionPayload({ contentOverrides, partsOverrides, stored: persistedSettings(), connectors })
      const updated = await updatePost(draftPostIdRef.current, {
        content: part1Content,
        parts: submitParts,
        topicTag: newPostTopicTag,
        communityId: newPostCommunityId,
        shareWithFollowers: newPostShareWithFollowers,
        isGhost: newPostIsGhost,
        eventDate: changedEventDate(eventDateIso),
        // Keep DB primary in sync with composer dropdown — clears to null
        // when multi-account scheduling is selected.
        socialConnectionId: newPostConnectionId,
        connectionContentOverrides: overridePayload,
        connectionPartsOverrides: partsOverridePayload,
        connectionPlatformSettings: connectionPlatformSettingsPayload,
        ...buildExtras(),
        expectEditVersion: editedFromVersion(),
      })
      serverIsThreadRef.current = updated.isThread
      persistedRef.current = updated
      return updated
    }
    // While this create is in flight a tag or a media upload waits on it (ensureDraftPost).
    const creating = createPost(
      part1Content,
      undefined,
      newPostConnectionId ?? undefined,
      newPostTopicTag ?? undefined,
      newPostCommunityId ?? undefined,
      newPostShareWithFollowers,
      submitParts,
      newPostIsGhost,
      eventDateIso,
      scopeForVariantPayload(contentOverrides, connectors),
      Object.fromEntries(
        Object.entries(scopeForVariantPayload(partsOverrides, connectors)).map(
          ([id, variantParts]) => [
            id,
            variantParts.map((part) => ({ content: part.content })),
          ],
        ),
      ),
      connectionPlatformSettingsPayload,
      buildExtras(),
    )
    const createdId = creating.then((post) => {
      draftPostIdRef.current = post.id
      setDraftPostId(post.id)
      return post.id
    })
    ensureDraftPostPromiseRef.current = createdId
    createdId.catch(() => {})
    try {
      const created = await creating
      await createdId
      serverIsThreadRef.current = created.isThread
      persistedRef.current = created
      return created
    } finally {
      if (ensureDraftPostPromiseRef.current === createdId) ensureDraftPostPromiseRef.current = null
    }
  }

  /**
   * What the save owes the post's files once it went through.
   * A file the user took off the saved post in this opening leaves it now —
   * never one the media being saved holds again (an Undo brought it back): its
   * mark just goes. A single post's new file order is sent now too, the files
   * still to go after the shown ones so positions stay unique (a thread's
   * parts carry theirs). A file already gone (404) counts as removed. A step
   * that fails keeps its mark and throws `MediaEditsNotSavedError`: the
   * composer stays open and nothing after the save runs on the post.
   */
  const finishMediaEdits = async (saved: Post): Promise<Post> => {
    if (sessionId) return saved
    const threadSave = isThread && !newPostIsGhost
    const shownIds = newPostMedia.map((item) => item.id)
    const held = new Set(threadSave ? threadPartsRef.current.flatMap((part) => part.mediaIds) : shownIds)
    for (const id of [...pendingMediaRemovalsRef.current]) {
      if (held.has(id)) pendingMediaRemovalsRef.current.delete(id)
    }
    let result = saved
    if (!threadSave) {
      const shown = new Set(shownIds)
      const onServer = new Set(saved.media.map((item) => item.id))
      const wanted = shownIds.filter((id) => onServer.has(id))
      const serverOrder = saved.media.map((item) => item.id).filter((id) => shown.has(id))
      if (serverOrder.some((id, index) => id !== wanted[index])) {
        const order = [...wanted, ...saved.media.map((item) => item.id).filter((id) => !shown.has(id))]
        try {
          await reorderMedia(saved.id, order)
        } catch {
          throw new MediaEditsNotSavedError("reorder")
        }
        const rank = new Map(order.map((id, index) => [id, index]))
        result = { ...saved, media: [...saved.media].sort((a, b) => (rank.get(a.id) ?? 0) - (rank.get(b.id) ?? 0)) }
      }
    }
    const marked = [...pendingMediaRemovalsRef.current]
    if (marked.length === 0) return result
    const results = await Promise.allSettled(marked.map((id) => deleteMedia(saved.id, id)))
    const gone = new Set(marked.filter((_, index) => {
      const outcome = results[index]
      return outcome.status === "fulfilled" || (outcome.reason instanceof ApiError && outcome.reason.status === 404)
    }))
    for (const id of gone) pendingMediaRemovalsRef.current.delete(id)
    if (gone.size < marked.length) throw new MediaEditsNotSavedError("delete")
    return {
      ...result,
      media: result.media.filter((item) => !gone.has(item.id)),
      segments: result.segments.map((segment) => ({ ...segment, media: segment.media.filter((item) => !gone.has(item.id)) })),
    }
  }

  /**
   * The save, then a channel whose own version came out the same as the shared
   * text follows the shared text again here too: the server keeps no version
   * equal to it (`post_variants.merge_*_overrides`), so the tab says what a
   * reopen will show.
   */
  const writeContentToServer = async (useScheduleAsEventDate = true): Promise<Post> => {
    const submitParts = newPostIsGhost ? collapsedParts() : buildSubmitParts()
    const shared = (submitParts && submitParts.length > 0 ? submitParts : [{ content: newPostContent }])
      .map((part) => part.content.trim())
    const written = await writeContent(useScheduleAsEventDate)
    // The text is on the server now, whatever a later step does.
    setSavedPost(written)
    if (!sessionId) wroteRef.current = written.id
    const saved = await finishMediaEdits(written)
    // An emptied caption on an Instagram or Facebook tab of a plain media post
    // is that account's own blank caption (`blankRootAllowed`), not the shared text.
    const partOneHasMedia = newPostMedia.some((item) => item.status === "uploaded")
    const ownBlank = (id: string) => !isThread && blankRootAllowed(
      connectors.find((connector) => connector.id === id)?.platform, partOneHasMedia, !!initialPost?.replyTo,
    )
    const sameText = Object.keys(contentOverrides).filter((id) => {
      const own = contentOverrides[id].trim()
      return own ? own === shared[0] : !ownBlank(id)
    })
    const sameParts = Object.keys(partsOverrides).filter((id) => {
      const own = partsOverrides[id].map((part) => part.content.trim())
      return own.length === shared.length && own.every((text, index) => text === shared[index])
    })
    if (sameText.length > 0 || sameParts.length > 0) {
      const drop = <T,>(map: Record<string, T>, ids: string[]) => {
        const next = { ...map }
        for (const id of ids) delete next[id]
        return next
      }
      if (sameText.length > 0) setContentOverrides((previous) => drop(previous, sameText))
      if (sameParts.length > 0) setPartsOverrides((previous) => drop(previous, sameParts))
      setVersionBases((previous) => drop(previous, [...sameText, ...sameParts]))
    }
    return saved
  }

  // A save's failure. The composer stays open with the user's text either way:
  // a copy saved elsewhere since says so and offers a reload, a broken server
  // never shows its raw status text.
  // `title`: what the refusal meant for the action that needed the save (a
  // row's Publish now: nothing was published), the reason under it.
  // `textSaved`: the text went through and a later step was refused, so the
  // reason never says the text is only in the editor.
  const showSaveError = (err: unknown, fallback: string, title?: string, textSaved = false) => {
    const say = (text: string, options?: Parameters<typeof toast.error>[1]) => title
      ? toast.error(title, { ...options, description: text === title ? undefined : text })
      : options ? toast.error(text, options) : toast.error(text)
    if (isPostChangedElsewhere(err)) {
      say(textSaved ? scheduleChangedText(intl.formatMessage) : postChangedText(intl.formatMessage), {
        duration: 15000,
        action: {
          label: intl.formatMessage({ id: "composer.toast.reload", defaultMessage: "Reload" }),
          onClick: () => window.location.reload(),
        },
      })
      return
    }
    say(isServerFailure(err)
      ? textSaved ? scheduleFailedRetryText(intl.formatMessage) : saveFailedKeepTextText(intl.formatMessage)
      : composerErrorText(err, fallback, intl.formatMessage, intl.locale))
  }

  const ensureMediaUploadsFinished = () => {
    if (!mediaIsUploading) return true
    toast.info(intl.formatMessage({ id: "composer.toast.wait_uploads", defaultMessage: "Wait for media uploads to finish." }))
    return false
  }

  const handleSavePost = async () => {
    if (!ensureMediaUploadsFinished()) return
    if (!contentValid) return
    if (xLinkViolation()) {
      xLinkPrice.guard(() => void handleSavePost())
      return
    }
    setIsCreating(true)
    try {
      const saved = await writeContentToServer(false)
      resetState()
      onOpenChange(false)
      onPostCreated(saved.id)
    } catch (err) {
      // Surface the failure — silently swallowing it left the user believing the
      // draft saved while the modal stayed open with their content intact.
      showSaveError(err, intl.formatMessage({ id: "composer.toast.save_post_failed", defaultMessage: "Failed to save post" }))
    } finally {
      setIsCreating(false)
    }
  }

  // Explicit "Save as Draft": persists the post content/media/eventDate without
  // creating any scheduled_posts rows. The schedule UI (always visible) is
  // ignored for this action; user can schedule the resulting draft later. Answers the draft's id
  // once it is saved.
  const handleSaveDraft = async (): Promise<string | undefined> => {
    if (!ensureMediaUploadsFinished()) return
    if (!contentValid) return
    if (xLinkViolation()) {
      xLinkPrice.guard(() => void handleSaveDraft())
      return
    }
    setIsCreating(true)
    try {
      const saved = await writeContentToServer(false)
      resetState()
      onOpenChange(false)
      onPostCreated(saved.id)
      return saved.id
    } catch (err) {
      showSaveError(err, intl.formatMessage({ id: "composer.toast.save_draft_failed", defaultMessage: "Failed to save draft" }))
    } finally {
      setIsCreating(false)
    }
  }

  // "Add to Drafts" (session context): the post being edited is a hidden
  // session_shadow, so saving it alone never reaches the Drafts list. Persist
  // the modal edits to the shadow first, then duplicate it into a fresh
  // independent draft (content + parts + media). The session post stays put.
  const handleAddToDrafts = async () => {
    if (!ensureMediaUploadsFinished()) return
    if (!contentValid) return
    if (xLinkViolation()) {
      xLinkPrice.guard(() => void handleAddToDrafts())
      return
    }
    setIsCreating(true)
    try {
      const saved = await writeContentToServer(false)
      const copy = await duplicatePost(saved.id)
      // Also reflect the edit in the in-chat card (session post), so saving a
      // draft doesn't leave the visible chat post stale.
      if (onApplyContent && !sessionId) {
        await onApplyContent(
          newPostContent,
          isThread ? (buildSubmitParts() ?? null) : null,
          contentOverrides,
          partsOverrides,
        )
      }
      resetState()
      onOpenChange(false)
      onPostCreated(copy.id)
      toast.success(intl.formatMessage({ id: "studio.project.copied_to_drafts", defaultMessage: "Copied to drafts" }), isOnPostsList() ? undefined : {
        action: {
          label: intl.formatMessage({ id: "studio.project.open_drafts", defaultMessage: "Open drafts" }),
          onClick: () => openPostsList(router.push),
        },
      })
    } catch (err) {
      showSaveError(err, intl.formatMessage({ id: "composer.toast.add_to_drafts_failed", defaultMessage: "Failed to add to drafts" }))
    } finally {
      setIsCreating(false)
    }
  }

  // "Apply changes" (chat, no schedule selected): save the edited text back to
  // the in-chat session post so the card updates in place — no new draft. Keeps
  // the DB shadow in sync too, so reopening "Edit & Schedule" shows the edit.
  const handleApplyChanges = async () => {
    if (!ensureMediaUploadsFinished()) return
    if (!contentValid || !onApplyContent) return
    if (xLinkViolation()) {
      xLinkPrice.guard(() => void handleApplyChanges())
      return
    }
    setIsCreating(true)
    try {
      const parts = isThread ? (buildSubmitParts() ?? null) : null
      await writeContentToServer(false)
      if (!sessionId) await onApplyContent(newPostContent, parts, contentOverrides, partsOverrides)
      resetState()
      onOpenChange(false)
    } catch (err) {
      showSaveError(err, intl.formatMessage({ id: "composer.toast.apply_changes_failed", defaultMessage: "Failed to apply changes" }))
    } finally {
      setIsCreating(false)
    }
  }

  const ensureDeliveryMediaReady = () => {
    if (!ensureMediaUploadsFinished()) return false
    if (mediaHasUploadErrors) {
      toast.error(intl.formatMessage({ id: "composer.toast.failed_media_before_delivery", defaultMessage: "Retry or remove failed media before delivery." }))
      return false
    }
    return true
  }

  return {
    buildSubmitParts, xLinkViolation, xLinkViolationForIds, xLinkPrice, writeContentToServer, handleSavePost,
    handleSaveDraft, handleAddToDrafts, handleApplyChanges, ensureDeliveryMediaReady, showSaveError,
    editedFromVersion, wroteRef,
  }
}

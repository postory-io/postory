"use client"

import { useEffect, useMemo, useState, type KeyboardEvent } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Dialog, DialogContent, DialogDescription } from "@/components/ui/dialog"
import { cn } from "@/lib/utils"
import { containsLink } from "@/lib/xLinks"
import { useAuth } from "@/hooks/useAuth"
import { useAccessState } from "@/hooks/useAccessState"
import { useReferenceData } from "@/hooks/useReferenceData"
import { useIsMobile } from "@/hooks/useIsMobile"
import { TikTokDeclaration } from "@/components/post/TikTokDeclaration"
import { ComposerActionBar } from "@/components/post/ComposerActionBar"
import type { ComposerView, CreatePostModalProps } from "@/components/post/composerContext"
import { useComposerState } from "@/components/post/useComposerState"
import { useComposerExtras } from "@/components/post/useComposerExtras"
import { useComposerQueue } from "@/components/post/useComposerQueue"
import { useComposerSplitActions } from "@/components/post/useComposerSplitActions"
import { useComposerAssistantFlow } from "@/components/post/useComposerAssistantFlow"
import { useComposerPlatformSettings } from "@/components/post/useComposerPlatformSettings"
import {
  useComposerAssistantState,
  useComposerAssistant,
  useComposerAssistantScope,
} from "@/components/post/useComposerAssistant"
import { useComposerMedia } from "@/components/post/useComposerMedia"
import { useComposerLifecycle } from "@/components/post/useComposerLifecycle"
import { useComposerPlanRows } from "@/components/post/useComposerPlanRows"
import { withContentWarnings } from "@/components/post/sessionPostLimits"
import { useComposerSavedRepeat } from "@/components/post/useComposerSavedRepeat"
import { useComposerVariants } from "@/components/post/useComposerVariants"
import { useComposerValidation } from "@/components/post/useComposerValidation"
import { useComposerSave } from "@/components/post/useComposerSave"
import { useComposerScheduleSubmit } from "@/components/post/useComposerScheduleSubmit"
import { useComposerPublish } from "@/components/post/useComposerPublish"
import { useComposerRowActions } from "@/components/post/useComposerRowActions"
import { useComposerArchive } from "@/components/post/useComposerArchive"
import { useComposerPrimary } from "@/components/post/useComposerPrimary"
import { useComposerThread } from "@/components/post/useComposerThread"
import { useComposerInitialStep } from "@/components/post/useComposerInitialStep"
import { useComposerScheduleControls } from "@/components/post/useComposerScheduleControls"
import { useComposerChannels } from "@/components/post/useComposerChannels"
import { useComposerFooter } from "@/components/post/useComposerFooter"
import { useFreshConnectors } from "@/components/post/useFreshConnectors"
import { ComposerHeader } from "@/components/post/ComposerHeader"
import { ComposerChangedBanner } from "@/components/post/ComposerChangedBanner"
import { useComposerLivePost, useComposerLiveSync, type LivePost } from "@/components/post/useComposerLivePost"
import { useComposerOpenInChat } from "@/components/post/useComposerOpenInChat"
import { useSaveAsSet } from "@/components/sets/ComposerSets"
import { ComposerEditorPane } from "@/components/post/ComposerEditorPane"
import { ComposerPreviewPane } from "@/components/post/ComposerPreviewPane"
import { ComposerAssistantSurface } from "@/components/post/ComposerAssistantSurface"
import { ComposerWhenControl } from "@/components/post/ComposerWhenControl"
import { ComposerRepeatControl } from "@/components/post/ComposerRepeatControl"
import { repeatRefusal } from "@/lib/capabilities"
import { ComposerLabelsButton, useComposerLabels } from "@/components/post/ComposerLabels"
import { ComposerConfirmDialogs } from "@/components/post/ComposerConfirmDialogs"
import { applyStyle, isComposerTextBox } from "@/components/post/composerTextInput"
import { holdComposerOpen } from "@/components/post/composerChannels"
import { buildDeliveryPlanDiff, scheduleToIso } from "@/components/post/composerScheduleDiff"
import { planEditedSince } from "@/components/post/composerPlan"
import { ComposerAltLedgerContext } from "@/components/post/composerAltLedger"
import { useClientReviewConfirm, type SaveFirstResult } from "@/components/review/useClientReviewConfirm"
import type { SplitAction } from "@/components/post/useComposerSplitActions"
import { getReviewRequest, type ClientReviewSummary } from "@/services/postReview"

/** ⌘/Ctrl + B, I, U: the toolbar's styles in the text box the user is in. */
const STYLE_KEYS = { b: "bold", i: "italic", u: "underline" } as const

/** The post window. A post changed elsewhere refreshes it in place, or on the banner's Reload starts it over (`useComposerLivePost`). */
export function CreatePostModal(props: CreatePostModalProps) {
  const live = useComposerLivePost(props.initialPost)
  return <PostWindow key={live.revision} {...props} initialPost={live.post} live={live} />
}

function PostWindow({
  live,
  open,
  onOpenChange,
  connectors: givenConnectors,
  filterConnectionId,
  onPostCreated,
  initialContent,
  initialPost,
  sessionId,
  chatPostId,
  savedDraftId,
  assistantCaller = sessionId ? "studio_modal" : "drafts_modal",
  assistantRefId,
  initialActiveConnectionId,
  initialCopyConnectionId,
  initialScheduleMode,
  initialScheduleAll,
  initialPublishNow,
  initialScheduledPosts,
  initialScheduledAt,
  initialConnectionIds,
  initialLibraryAssets,
  initialStep,
  onScheduledChange,
  onPickExistingPost,
  onOpenPost,
  setMode = false,
  suppressScheduleToast = false,
  onApplyContent,
}: CreatePostModalProps & { live: LivePost }) {
  const { user } = useAuth()
  const { planFirst } = useAccessState()
  const { data: referenceData } = useReferenceData()
  const isMobile = useIsMobile()
  const intl = useIntl()
  const isEditMode = !!initialPost
  // Read again after a reconnect in the Channels tab the composer opened.
  const freshConnectors = useFreshConnectors(open, givenConnectors)
  // While open, a reconnect another part of the app starts goes to a new tab.
  useEffect(() => (open ? holdComposerOpen() : undefined), [open])

  // A card's quick button opens the composer on its step (`initialStep`): once per opening.
  const takeInitialStep = useComposerInitialStep(open, initialStep)

  const base = {
    open, onOpenChange, connectors: freshConnectors, filterConnectionId, onPostCreated, initialContent, initialPost, sessionId,
    chatPostId, savedDraftId, assistantCaller, assistantRefId,
    initialActiveConnectionId, initialCopyConnectionId, initialScheduleMode, initialScheduleAll, initialPublishNow, initialScheduledPosts,
    initialScheduledAt, initialConnectionIds, initialLibraryAssets, initialStep, onScheduledChange, onPickExistingPost, onOpenPost, setMode, suppressScheduleToast, onApplyContent,
    user, referenceData, isMobile, isEditMode, takeInitialStep,
  }
  const stateCtx = { ...base, ...useComposerState(base) }
  const extrasCtx = { ...stateCtx, ...useComposerExtras(stateCtx) }
  const settings = useComposerPlatformSettings(extrasCtx)
  const { connectionPlatformSettings } = settings
  const connectors = useMemo(
    () => withContentWarnings(freshConnectors, (id) => connectionPlatformSettings[id]?.networkSettings),
    [freshConnectors, connectionPlatformSettings],
  )
  const platformSettingsCtx = { ...extrasCtx, ...settings, connectors }
  const assistantStateCtx = { ...platformSettingsCtx, ...useComposerAssistantState(platformSettingsCtx) }
  const mediaCtx = {
    ...assistantStateCtx, ...useComposerMedia(assistantStateCtx), ...useComposerPlanRows(assistantStateCtx),
    ...useComposerSavedRepeat(assistantStateCtx),
  }
  const lifecycleCtx = { ...mediaCtx, ...useComposerLifecycle(mediaCtx) }
  const assistantCtx = { ...lifecycleCtx, ...useComposerAssistant(lifecycleCtx) }
  const variantsCtx = { ...assistantCtx, ...useComposerVariants(assistantCtx) }
  const assistantScopeCtx = { ...variantsCtx, ...useComposerAssistantScope(variantsCtx) }
  const validationCtx = { ...assistantScopeCtx, ...useComposerValidation(assistantScopeCtx) }
  const saveCtx = { ...validationCtx, ...useComposerSave(validationCtx) }
  const scheduleSubmitCtx = { ...saveCtx, ...useComposerScheduleSubmit(saveCtx) }
  const queueCtx = { ...scheduleSubmitCtx, ...useComposerQueue(scheduleSubmitCtx) }
  const publishCtx = { ...queueCtx, ...useComposerPublish(queueCtx) }
  const rowActionsCtx = { ...publishCtx, ...useComposerRowActions(publishCtx) }
  const archiveCtx = { ...rowActionsCtx, ...useComposerArchive(rowActionsCtx) }
  const primaryCtx = { ...archiveCtx, ...useComposerPrimary(archiveCtx) }
  const threadCtx = { ...primaryCtx, ...useComposerThread(primaryCtx) }
  const scheduleControlsCtx = { ...threadCtx, ...useComposerScheduleControls(threadCtx) }
  const channelsCtx = { ...scheduleControlsCtx, ...useComposerChannels(scheduleControlsCtx) }
  const footerCtx = { ...channelsCtx, ...useComposerFooter(channelsCtx) }
  const splitCtx = { ...footerCtx, ...useComposerSplitActions(footerCtx) }
  const c: ComposerView = { ...splitCtx, ...useComposerAssistantFlow(splitCtx) }
  const {
    assistantOpen, setAssistantOpen, assistantDrawer, isBusy, handleSaveDraft,
    handleCancelCreate, splitActions: planActions, primary: planPrimary, issues, focusOn, saveDraftLabel, saveDraftDisabled,
    saveDraftReason, mediaActionStatus, phoneView, draftPostId, ensureDraftPost, existingRows,
    selectedScheduleAccounts, repeatChoice, setRepeatChoice, savedRepeat, assistantBusy,
  } = c
  const openInChat = useComposerOpenInChat(c)
  const { changedElsewhere, reload } = useComposerLiveSync(c, live)
  // A post sent to a client for approval: scheduling or
  // publishing it while the client has not approved it, or approved an earlier
  // version, asks once with the reason; Continue goes ahead as before.
  const [clientReview, setClientReview] = useState<ClientReviewSummary | null>(initialPost?.clientReview ?? null)
  const [reviewFor, setReviewFor] = useState(initialPost)
  if (reviewFor !== initialPost) {
    setReviewFor(initialPost)
    setClientReview(initialPost?.clientReview ?? null)
  }
  // The post as its opener listed it may predate a request (the posts list):
  // the composer reads the post's request once on open.
  const reviewPostId = isEditMode ? (draftPostId ?? initialPost?.id ?? null) : null
  useEffect(() => {
    if (!open || !initialPost?.id || sessionId) return
    let live = true
    getReviewRequest(initialPost.id)
      .then((request) => {
        if (live) setClientReview(request ? { status: request.status, changed_since: request.changed_since, decided_at: request.decided_at ?? null } : null)
      })
      .catch(() => { /* the guard reads it again before a send */ })
    return () => { live = false }
  }, [open, initialPost?.id, sessionId])
  // An approved post's send saves the edit first (no schedule write) and the
  // server says whether the client saw this copy. Copy a save would refuse
  // (files uploading, an empty part) is left to the send's own checks.
  // A save that went through is the composer's saved copy, as a normal save's:
  // Close asks to discard only what it did not write — the delivery plan
  // (a time, a channel's schedule) — never the saved edit.
  const saveBeforeReviewRead = async (): Promise<SaveFirstResult> => {
    if (c.mediaIsUploading || c.mediaHasUploadErrors || !c.contentValid) return { saved: false, scheduled: false, planPending: false }
    c.setIsCreating(true)
    try {
      await c.writeContentToServer(false)
      const plan = buildDeliveryPlanDiff({
        selectedIds: c.selectedScheduleAccounts, schedules: c.schedules, existingRows: c.existingRows,
        modeFor: c.scheduleModeForAccount,
      })
      // Only what the user changed in the plan is unsaved: a draft opens with a
      // time the composer filled itself, which the diff counts as a new delivery.
      const opened = c.openedPlan()
      const edited = !opened || planEditedSince(opened, {
        selected: c.selectedScheduleAccounts, schedules: c.schedules, deliveryTime: c.deliveryTime,
        perChannelTimes: c.perChannelTimes, scheduleMode: c.scheduleMode, mixedModes: c.preserveExistingScheduleModes,
      })
      const planPending = !plan.isEmpty && edited
      c.setHasPendingEdits(planPending)
      const scheduled = Object.values(c.existingRows).some((row) => row.status === "pending" && row.mode === "auto")
      return { saved: true, scheduled, planPending }
    } catch (err) {
      c.showSaveError(err, intl.formatMessage({ id: "composer.toast.save_post_failed", defaultMessage: "Failed to save post" }))
      return false
    } finally {
      c.setIsCreating(false)
    }
  }
  const reviewConfirm = useClientReviewConfirm(reviewPostId, clientReview, setClientReview, saveBeforeReviewRead)
  const SENDS: SplitAction["key"][] = ["schedule", "publish", "queue"]
  const tags = useComposerLabels(`${open}:${initialPost?.id ?? ""}`, initialPost?.labels, ensureDraftPost)
  const saveAsSet = useSaveAsSet(c, tags.settled)
  // Creating a Set: Save set is the footer's one action, and ⌘/Ctrl+Enter's.
  const saveSet = setMode ? saveAsSet.action : null
  const primary = saveSet
    ? { label: saveSet.label, handler: saveSet.onSelect, disabled: saveSet.disabled, reason: saveAsSet.reason }
    : { ...planPrimary, handler: reviewConfirm.guard(planPrimary.handler) }
  const guarded = planActions.map((action) =>
    SENDS.includes(action.key) ? { ...action, onSelect: () => { void reviewConfirm.guard(action.onSelect)() } } : action)
  // Save as set after Save draft, before Cancel schedule and Move to archive.
  const setAt = guarded.findIndex((action) => action.key === "cancel" || action.key === "archive")
  const splitActions = saveAsSet.action
    ? setAt < 0 ? [...guarded, saveAsSet.action] : [...guarded.slice(0, setAt), saveAsSet.action, ...guarded.slice(setAt)]
    : guarded

  // Opened by a card's "Make it a thread" (`initialStep` move_link): the issue's own
  // one-click fix, once the post and its channels have loaded (the issue is theirs).
  const moveLinkFirst = initialStep === "move_link" && c.planResolved && draftPostId === initialPost?.id && c.xLinkPrice.eligibleCount > 0
  useEffect(() => {
    if (!moveLinkFirst) return
    const frame = requestAnimationFrame(() => {
      if (takeInitialStep("move_link")) c.convertLinkToThread(containsLink(c.newPostContent) ? "shared" : c.xLinkPrice.eligibleIds[0])
    })
    return () => cancelAnimationFrame(frame)
    // Once, when the issue is first there.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [moveLinkFirst])

  // From 1280px the open assistant is a column of its own between the editor
  // and the preview; below that a drawer, the preview staying in its place.
  const assistantMiddle = assistantOpen && !assistantDrawer

  // A repeat starts from a delivery time: offered once the post has one or
  // gets one, and shown on a draft that still holds one (or whose read failed);
  // never for a Studio shadow or a reply (the API refuses both).
  const scheduled = isEditMode && Object.keys(existingRows).length > 0
  const showRepeat = !sessionId && !initialPost?.replyTo && (scheduled || selectedScheduleAccounts.size > 0
    || !!savedRepeat.state?.interval || savedRepeat.load === "error")
  // The earliest time picked: a repeat's first copy comes one interval after it.
  const repeatAnchor = [...selectedScheduleAccounts].map((id) => scheduleToIso(c.schedules[id]))
    .filter((iso): iso is string => !!iso).sort((a, b) => new Date(a).getTime() - new Date(b).getTime())[0] ?? null
  const hasXTarget = connectors.some((connector) => connector.platform === "x"
    && (selectedScheduleAccounts.has(connector.id) || !!existingRows[connector.id]))
  const repeatRefused = repeatRefusal(
    connectors.filter((connector) => selectedScheduleAccounts.has(connector.id)
      || (existingRows[connector.id] && !["cancelled", "skipped"].includes(existingRows[connector.id].status)))
      .map((connector) => connector.platform),
    intl.locale,
  )

  // One answer to "may the primary go now?" for the button and ⌘/Ctrl+Enter.
  const primaryBlocked = primary.disabled || isBusy

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!(event.metaKey || event.ctrlKey) || event.altKey) return
    if (event.key === "Enter") {
      // ⌘/Ctrl+Enter sends the post only from the composer itself: never a key
      // another control already handled (the assistant's send), the assistant's
      // own box, or a dialog or menu opened over the composer (a portal).
      const target = event.target as Element
      if (event.defaultPrevented || !event.currentTarget.contains(target)
        || target.closest?.("[data-testid='composer-assistant']")) return
      event.preventDefault()
      if (!setMode && !isBusy && planFirst()) return
      if (!primaryBlocked) {
        void primary.handler()
        return
      }
      if (isBusy) return
      // Blocked: say why, as the disabled button's tooltip does (it was
      // silent), and with no channel ticked, take the user to the channel row.
      if (primary.reason) toast.info(primary.reason, { id: "composer-send-blocked" })
      if (c.variantConnectionIds.size === 0) {
        event.currentTarget.querySelector<HTMLElement>("[data-testid='composer-channel']")?.focus()
      }
      return
    }
    const style = STYLE_KEYS[event.key.toLowerCase() as keyof typeof STYLE_KEYS]
    if (style && !event.shiftKey && isComposerTextBox(event.target as Element)) {
      event.preventDefault()
      applyStyle(event.target as HTMLTextAreaElement, style)
    }
  }

  return (
    <ComposerAltLedgerContext.Provider value={c.altLedger}>
      <Dialog open={open} onOpenChange={(o) => { if (!o) handleCancelCreate(); else onOpenChange(true) }}>
        <DialogContent
          data-testid="composer-modal"
          showCloseButton={false}
          onKeyDown={onKeyDown}
          // The first Set replaces the empty page, its button too, with the list: focus goes to the list's button.
          onCloseAutoFocus={setMode ? (e) => {
            e.preventDefault()
            document.querySelector<HTMLElement>("[data-new-set]")?.focus()
          } : undefined}
          onEscapeKeyDown={(e) => {
            if (isBusy) {
              e.preventDefault()
              return
            }
            // A block that owns its Escape takes it (an account's settings, a board form).
            if (e.target instanceof Element && e.target.closest("[data-escape-local]")) {
              e.preventDefault()
              return
            }
            // First Escape closes the assistant, second closes the modal.
            // (The mobile drawer is its own topmost Radix layer and already
            // swallows Escape itself.)
            if (assistantMiddle) {
              e.preventDefault()
              setAssistantOpen(false)
            }
          }}
          className="flex h-dvh max-h-none w-full max-w-none flex-col gap-0 overflow-hidden rounded-none border-0 bg-background p-0 left-0 top-0 translate-x-0 translate-y-0 sm:max-w-none md:left-6 md:top-11 md:h-[calc(100dvh-68px)] md:w-[calc(100vw-48px)] md:rounded-[20px] md:border md:border-line2 md:shadow-float short:left-0 short:top-0 short:h-dvh short:w-full short:rounded-none short:border-0"
        >
          <DialogDescription className="sr-only">
            {isEditMode
              ? intl.formatMessage({ id: "composer.header.description_edit", defaultMessage: "Edit post" })
              : intl.formatMessage({ id: "composer.header.description_new", defaultMessage: "Write a new post" })}
          </DialogDescription>
          <ComposerHeader c={c} clientReview={clientReview} onClientReviewChange={setClientReview} openInChat={openInChat} />
          {changedElsewhere && <ComposerChangedBanner onReload={reload} disabled={isBusy} />}
          {/* Almost the whole window: 24px at the
              sides, 44px above, 24px below. Editor left (~62%, capped so its
              lines stay readable on a wide screen), the preview right, taking
              the rest. The assistant opens as a third column in the middle
              from 1280px (the post and its preview stay in
              sight), in the preview's place below that, and as a drawer on a
              phone. A phone shows one pane at a time (the header's Preview
              toggle). */}
          <div
            className="flex min-h-0 flex-1 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden"
            inert={isBusy}
            aria-busy={isBusy || undefined}
          >
            <div
              className={cn(
                "flex min-w-0 flex-1 flex-col p-4 lg:min-h-0",
                assistantMiddle && "lg:flex-[1.4]",
                phoneView === "preview" && "max-lg:hidden",
              )}
              data-composer-pane="editor"
              data-phone-hidden={phoneView === "preview" || undefined}
            >
              <ComposerEditorPane c={c} labels={tags.labels} />
            </div>
            {assistantMiddle && (
              <div className="flex min-h-0 w-[32%] min-w-[400px] shrink-0 flex-col border-l border-line2 p-4">
                <ComposerAssistantSurface c={c} openInChat={openInChat} />
              </div>
            )}
            <div
              className={cn(
                // The preview reads at a feed post's width: the card at most
                // ~508px (at ~600px "…");
                // the editor takes the rest.
                "flex min-w-0 flex-1 flex-col border-line2 bg-background-secondary/40 p-4 lg:min-h-0 lg:max-w-[540px] lg:overflow-y-auto lg:border-l",
                !assistantMiddle && "lg:w-[38%] lg:flex-none",
                phoneView !== "preview" && "max-lg:hidden",
              )}
            >
              <div className="mx-auto flex min-h-0 w-full max-w-[540px] flex-1 flex-col">
                {!assistantMiddle && <ComposerAssistantSurface c={c} openInChat={openInChat} />}
                <ComposerPreviewPane c={c} />
              </div>
            </div>
          </div>
          <ComposerActionBar
            isBusy={isBusy}
            left={(
              <>
                {!sessionId && (
                  <ComposerLabelsButton labels={tags.labels} onToggle={tags.toggle} disabled={assistantBusy || isBusy} labeled />
                )}
                {showRepeat && !setMode && (
                  <ComposerRepeatControl
                    postId={draftPostId ?? initialPost?.id ?? null}
                    scheduled={scheduled}
                    saved={savedRepeat}
                    hasXTarget={hasXTarget}
                    pending={repeatChoice}
                    onPendingChange={setRepeatChoice}
                    anchorAt={repeatAnchor}
                    refused={repeatRefused}
                    inline
                    // Whether a change applies now or waits for a schedule is unknown till the deliveries are read.
                    disabled={isBusy || !c.planResolved}
                  />
                )}
              </>
            )}
            notice={!setMode && c.tiktokTerms && <TikTokDeclaration branded={c.tiktokTerms.branded} />}
            primaryOnly={setMode}
            when={<ComposerWhenControl c={c} />}
            saveDraftLabel={saveDraftLabel}
            onSaveDraft={handleSaveDraft}
            saveDraftDisabled={saveDraftDisabled}
            saveDraftReason={saveDraftReason}
            primaryLabel={primary.label}
            primaryDisabled={primaryBlocked}
            primaryReason={primary.reason}
            onPrimary={primary.handler}
            menuActions={splitActions}
            issues={issues}
            onIssue={focusOn}
            onReconnect={(key) => {
              const issue = issues.find((item) => item.key === key)
              channelsCtx.openReconnect(issue?.focus?.kind === "channel" ? issue.focus.connectionId : null)
            }}
            onMoveLink={c.moveLinkFor}
            deliveryMediaStatus={mediaActionStatus}
          />
        </DialogContent>
      </Dialog>

      <ComposerConfirmDialogs c={c} />
      {reviewConfirm.dialog}
      {saveAsSet.dialog}
    </ComposerAltLedgerContext.Provider>
  )
}

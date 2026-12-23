import { useState, useCallback, useEffect, useLayoutEffect, useRef, useMemo } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { useAccessState } from "@/hooks/useAccessState"
import { assistantErrorReply, assistantReplyLanguage, assistantShortfall } from "@/components/post/assistantReply"
import {
  assistantEdit, type AiSource, type AssistantAction, type AssistantChannel, type AssistantEditResponse, type QuickAction,
} from "@/services/assistant"
import {
  useAssistantDrawer, type AssistantChatMessage, type AssistantRequestRecord,
} from "@/components/post/PostAssistantPanel"
import type { ConnectorResponse } from "@/types/connector"
import type { CopilotAction } from "@/components/post/AssistantQuickActions"
import { useAssistantCopyParts, type CopySnapshot } from "@/components/post/composerAssistantParts"
import type { PartInput } from "@/types/post"
import { accountCharHardLimit, platformDisplayName } from "@/components/post/sessionPostLimits"
import { accountLabel } from "@/lib/platformNames"
import { sharedTextTargets } from "@/lib/accountParts"
import { assistantOverLimitNote } from "@/components/post/assistantOverLimit"
import { languageDisplayName } from "@/utils/languageName"
import type {
  ComposerPlatformSettingsStage,
  ComposerLifecycleStage,
  ComposerVariantsStage,
} from "@/components/post/composerContext"

export function useComposerAssistantState(ctx: ComposerPlatformSettingsStage) {
  const {
    newPostConnectionId, selectedPublishAccounts, activeCopyTarget, selectedScheduleAccounts,
    contentOverrides, partsOverrides,
  } = ctx

  /* ─── Post AI assistant (ephemeral — history wiped when the modal closes) ─── */
  const [assistantOpen, setAssistantOpen] = useState(false)
  const [assistantMessages, setAssistantMessages] = useState<AssistantChatMessage[]>([])
  const [assistantInput, setAssistantInput] = useState("")
  const [assistantBusy, setAssistantBusy] = useState(false)
  const [assistantSource, setAssistantSource] = useState<AiSource>("api")
  // The user's live selection inside the post textarea — lets them ask the
  // assistant to rework just the highlighted part.
  const [assistantSelection, setAssistantSelection] = useState("")
  // Bumped on modal close / thread switch so an in-flight assistant response
  // can't write into freshly-reset state (the modal stays mounted).
  const assistantSessionRef = useRef(0)
  const assistantCopyTargetRef = useRef("original:")
  // Below 1280px the assistant is a bottom drawer instead of a column.
  const assistantDrawer = useAssistantDrawer()

  // The accounts the copy being edited goes to, as its counters measure it: an
  // account's version that account, the Original every ticked one without its own
  // version (none ticked: the composer's account).
  const assistantRecipientIds = useMemo((): string[] => {
    if (activeCopyTarget !== "shared") return [activeCopyTarget]
    const targetIds = new Set([...selectedPublishAccounts, ...selectedScheduleAccounts])
    if (targetIds.size > 0) return sharedTextTargets(targetIds, contentOverrides, partsOverrides)
    return newPostConnectionId ? [newPostConnectionId] : []
  }, [activeCopyTarget, selectedPublishAccounts, selectedScheduleAccounts, contentOverrides, partsOverrides, newPostConnectionId])
  // A sole recipient's voice context; a copy for several stays account-neutral
  // instead of inheriting an arbitrary primary bio.
  const assistantConnectionId = assistantRecipientIds.length === 1 ? assistantRecipientIds[0] : null
  const deliveryTargetSignature = useMemo(
    () => [...new Set([...selectedPublishAccounts, ...selectedScheduleAccounts])].sort().join(","),
    [selectedPublishAccounts, selectedScheduleAccounts],
  )
  const assistantContextSignature = activeCopyTarget === "shared"
    ? `original:${deliveryTargetSignature}`
    : `account:${activeCopyTarget}`
  // Read after an awaited reply: the context the composer is in by then.
  const assistantContextSnapshotRef = useRef(assistantContextSignature)
  useLayoutEffect(() => {
    assistantContextSnapshotRef.current = assistantContextSignature
  }, [assistantContextSignature])

  // The applied edit the user kept: its Keep · Undo · Try again bar is gone.
  const [assistantKept, setAssistantKept] = useState<AssistantChatMessage | null>(null)
  // Channels whose own version "Adapt for each channel" wrote: marked AI in their tab.
  const [aiVersionIds, setAiVersionIds] = useState<ReadonlySet<string>>(() => new Set())
  // A red counter's "Shorten for X with AI": run once its channel's copy is the active one.
  const [pendingCut, setPendingCut] = useState<PendingCut | null>(null)
  // A starter chip ("Make a thread about…") prefilled the input: a thread asks for parts.
  const [assistantStarter, setAssistantStarter] = useState<AssistantStarter | null>(null)
  // The one part (1-based) the assistant works on; null: every part (the picker's).
  const [assistantPart, setAssistantPart] = useState<number | null>(null)
  // Bumped to focus the assistant's input (a starter chip put text in it).
  const [assistantFocusSignal, setAssistantFocusSignal] = useState(0)

  return {
    assistantOpen, setAssistantOpen, assistantMessages, setAssistantMessages, assistantInput,
    setAssistantInput, assistantBusy, setAssistantBusy, assistantSelection, setAssistantSelection,
    assistantSessionRef, assistantCopyTargetRef, assistantDrawer, assistantConnectionId,
    assistantRecipientIds, assistantContextSignature, assistantContextSnapshotRef, assistantKept, setAssistantKept,
    aiVersionIds, setAiVersionIds, pendingCut, setPendingCut, assistantStarter, setAssistantStarter,
    assistantFocusSignal, setAssistantFocusSignal, assistantSource, setAssistantSource,
    assistantPart, setAssistantPart,
  }
}

/** A Shorten for one channel, waiting for that channel's copy to be the active one. */
export interface PendingCut {
  /** The channel to shorten for; null when the post has one channel (its shared text). */
  connectionId: string | null
  limit: number
  /** Set one render after the switch, so the run reads the switched context. */
  armed: boolean
}

/** What a starter chip asked the assistant to write: one post, or a thread (parts). */
export type AssistantStarter = "post" | "thread"

type EditorSelection = { value: string; selectionStart: number | null; selectionEnd: number | null }

/** The text the editor has selected now (trimmed), "" when nothing is: the chip's text. */
export function editorSelection(editor: EditorSelection | null | undefined): string {
  if (!editor) return ""
  const { selectionStart, selectionEnd, value } = editor
  return selectionStart != null && selectionEnd != null && selectionStart !== selectionEnd
    ? value.substring(selectionStart, selectionEnd).trim()
    : ""
}

export function useComposerAssistant(ctx: ComposerLifecycleStage) {
  const {
    isThread, contentTextareaRef, contentOverrides, setContentOverrides, partsOverrides, activeCopyTarget,
    sessionId, assistantCaller, assistantRefId,
    activeCopyContent, setCopyContent, activeCopySnapshotRef, setAssistantOpen, assistantMessages,
    setAssistantMessages, setAssistantInput, setAssistantBusy, assistantBusy, setAssistantSelection,
    assistantSelection, assistantSessionRef, assistantConnectionId, assistantRecipientIds, assistantContextSignature,
    assistantContextSnapshotRef, connectors, selectedPublishAccounts, selectedScheduleAccounts,
    livePartsRevision, assistantInput, assistantStarter, setAssistantStarter, setAiVersionIds, assistantKept,
    mediaIsUploading, assistantSource, assistantPart, setAssistantPart,
  } = ctx
  const { copyParts, snapshot, writeParts, restoreSnapshot } = useAssistantCopyParts(ctx)
  const intl = useIntl()
  const { formatMessage } = intl
  const { planFirst } = useAccessState()
  // A rewrite into parts (or back to one) rebuilds them from the files they hold now:
  // one still uploading lands on no part, hidden yet saved with the post. So no parts
  // write runs while an upload does — asked before the call, read again when the
  // answer lands (an upload may start meanwhile).
  const uploadingRef = useRef(mediaIsUploading)
  useLayoutEffect(() => { uploadingRef.current = mediaIsUploading }, [mediaIsUploading])
  const waitUploadsLine = useCallback(
    () => formatMessage({ id: "composer.toast.wait_uploads", defaultMessage: "Wait for media uploads to finish." }),
    [formatMessage],
  )
  const waitForUploads = useCallback((): boolean => {
    if (!uploadingRef.current) return false
    toast.info(waitUploadsLine())
    return true
  }, [waitUploadsLine])
  // The chat reply in the UI language (es → "Spanish"); en sends nothing.
  const replyLanguage = assistantReplyLanguage(intl.locale)

  const auditCaller = assistantCaller ?? (sessionId ? "studio_modal" : "other")
  const auditRefId = auditCaller === "studio_modal" ? (sessionId ?? assistantRefId ?? undefined) : undefined

  /* ─── Post AI assistant handlers ─── */

  // Track the current textarea selection so quick actions / the chat can target
  // just the highlighted part. `onSelect` fires on any selection change (mouse
  // or keyboard); a collapsed selection clears it.
  const captureAssistantSelection = useCallback(() => {
    const ta = contentTextareaRef.current
    if (!ta) return
    setAssistantSelection(editorSelection(ta))
  }, [])

  // Clear the "editing selection" chip and collapse the textarea's highlight.
  const clearAssistantSelection = useCallback(() => {
    setAssistantSelection("")
    const ta = contentTextareaRef.current
    if (ta) ta.setSelectionRange(ta.selectionStart, ta.selectionStart)
  }, [])

  // The chip is the editor's live selection. Text replaced in code (a quick action,
  // an Undo, a version switch) collapses the textarea's highlight without a select
  // event, so on every content change the chip is read again from the editor: a
  // highlight that is gone takes the chip with it, never "Editing selection: <old
  // text>". A thread has no single editor, and reads no selection.
  useEffect(() => {
    if (!assistantSelection) return
    setAssistantSelection(isThread ? "" : editorSelection(contentTextareaRef.current))
    // Only a content change re-reads it; the user's own selecting runs onSelect.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeCopyContent, isThread])

  // The assistant works on a single post and on a thread alike. A switch in or
  // out of thread mode only drops an in-flight response, so it can't overwrite
  // content that has since changed shape; the panel stays open.
  const threadModeRef = useRef(isThread)
  useEffect(() => {
    if (threadModeRef.current === isThread) return
    threadModeRef.current = isThread
    assistantSessionRef.current++
    setAssistantBusy(false)
  }, [isThread])

  // The network Adapt writes for: the account the assistant is pointed at.
  const assistantAdaptNetwork = useMemo(() => {
    const connector = connectors.find((item) => item.id === assistantConnectionId)
    return connector ? platformDisplayName(connector.platform) : null
  }, [connectors, assistantConnectionId])

  // The active copy's parts as they read now (the picker's, when there are several).
  const assistantPartTexts = useMemo(
    () => copyParts(activeCopyTarget).map((part) => part.content),
    // livePartsRevision: the Original's thread parts live in a ref, bumped on each edit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [copyParts, activeCopyTarget, activeCopyContent, livePartsRevision],
  )
  // A removed part may be the picked one, or move another into its place: back to all.
  const partCount = assistantPartTexts.length
  const partCountRef = useRef(partCount)
  useEffect(() => {
    if (partCount < partCountRef.current) setAssistantPart(null)
    partCountRef.current = partCount
  }, [partCount, setAssistantPart])
  // What an action is about to work on; nothing in it, nothing to act on.
  const assistantTargetText = assistantPart ? assistantPartTexts[assistantPart - 1] ?? "" : activeCopyContent
  // The part Make a thread splits: the picked one, else the post itself. None where a
  // channel's own version would lose track: it takes the shared parts' files and waits by
  // place, so a split would hand the comment's to the post's second piece.
  const threadSplitPart = assistantPart ?? 1
  const threadSplitBlocked = activeCopyTarget !== "shared" && partCount > 1
    && copyParts("shared").slice(1).some((part) => part.mediaIds.length > 0 || !!part.delaySeconds)

  // The accounts the edited copy goes to. Their limits are the composer counters'.
  const limitConnectors = useMemo(
    () => connectors.filter((item) => assistantRecipientIds.includes(item.id)),
    [connectors, assistantRecipientIds],
  )

  // Each part's cap for a parts edit with no single account (the server reads an
  // account's own): the strictest write-for limit across the accounts it goes to.
  const strictestTargetLimit = useMemo(() => {
    if (assistantConnectionId) return null
    const limits = limitConnectors.map(accountCharHardLimit)
    return limits.length ? Math.min(...limits) : null
  }, [limitConnectors, assistantConnectionId])

  // One error-to-reply mapping: out of credits, an unverified email (a retry
  // can never work), else the generic reply.
  const failureMessage = useCallback((e: unknown) => assistantErrorReply(formatMessage, e), [formatMessage])

  // The line under an edit of the Original naming the destination accounts that keep
  // their own version: the edit is not in them (after Improve and Make a
  // thread, @postory_io's tab still showed its own, pre-Improve copy, unannounced).
  const ownVersionNote = useCallback((): string => {
    const handles = connectors
      .filter((item) => (selectedPublishAccounts.has(item.id) || selectedScheduleAccounts.has(item.id))
        && (contentOverrides[item.id] !== undefined || partsOverrides[item.id] !== undefined))
      .map((item) => accountLabel(item))
    if (!handles.length) return ""
    return formatMessage(
      { id: "composer.assistant.own_version_note", defaultMessage: "{count, plural, one {{handles} keeps its own version} other {{handles} keep their own versions}}, so this change isn't there — open {count, plural, one {its tab} other {each tab}} to update it, or press Use shared text again there." },
      { count: handles.length, handles: intl.formatList(handles, { type: "conjunction" }) },
    )
  }, [connectors, selectedPublishAccounts, selectedScheduleAccounts, contentOverrides, partsOverrides, formatMessage, intl])

  // The line under a reply naming each part still over its cap, in the counters' terms.
  const overLimitNote = useCallback((res: AssistantEditResponse, asked?: number) => assistantOverLimitNote(intl, {
    texts: res.new_parts ?? [], over: res.parts_over_limit ?? [], partLimit: res.part_limit,
    connectors: limitConnectors, asked,
  }), [intl, limitConnectors])

  /**
   * One assistant call on the active copy. In thread mode, or for a copilot
   * action, the copy goes as parts and the answer comes back as parts, written
   * into the same field (the Original or that account's version). `bubble` is
   * the user's turn as shown; `instruction` is what is sent.
   */
  // The channels the post goes to and each one's limit, as the counters count
  // them: every request says where the copy is published.
  const requestChannels = useMemo((): AssistantChannel[] => {
    const seen = new Set<string>()
    const channels: AssistantChannel[] = []
    for (const connector of limitConnectors) {
      const limit = accountCharHardLimit(connector)
      const channel = { label: platformDisplayName(connector.platform), char_limit: Number.isFinite(limit) ? limit : null }
      const key = `${channel.label}:${channel.char_limit}`
      if (!seen.has(key)) channels.push(channel)
      seen.add(key)
    }
    return channels
  }, [limitConnectors])

  // The call in flight: Stop aborts it, and its answer, if it still comes, is dropped.
  const assistantAbortRef = useRef<AbortController | null>(null)

  const runEdit = useCallback(
    async ({ instruction, bubble, action, cutLimit, asParts, typed, quickAction, formatRules, editPart, retryOf, again }: {
      instruction: string
      bubble: string
      action?: AssistantAction
      /** Format / Fix grammar / Fix & format: the server adds the user's format rules. */
      quickAction?: QuickAction
      /** The user's format rules without a quick action (Cut's "then format it"). */
      formatRules?: boolean
      cutLimit?: number
      /** The one part it is about, null for all; unset: the picked one. */
      editPart?: number | null
      /** Ask for parts with no action: a starter's thread. */
      asParts?: boolean
      /** The user's own typed text (the send box), not a one-tap command's. */
      typed?: boolean
      /** Try again: the edit whose request runs again on the copy it started from. */
      retryOf?: AssistantChatMessage
      /** Retry of a call that failed or was stopped: its selection and history as first sent. */
      again?: AssistantRequestRecord
    }) => {
      const trimmed = instruction.trim()
      if (!trimmed || assistantBusy || planFirst()) return
      const inParts = isThread || !!action || !!asParts
      if (inParts && waitForUploads()) return
      const copyTarget = activeCopyTarget
      // A Try again starts from the copy the edit it replaces started from.
      const base = retryOf?.request ? retryOf : undefined
      const selection = inParts ? "" : base ? base.request!.selection : again ? again.selection : assistantSelection
      const postBefore = base ? base.prevPostText ?? activeCopyContent : activeCopyContent
      const partsBefore = base?.partsSnapshot ? snapshotParts(base.partsSnapshot, copyTarget, copyParts) : copyParts(copyTarget)
      const partsSnapshot = base ? base.partsSnapshot : inParts ? snapshot(copyTarget) : undefined
      const asked = editPart === undefined ? assistantPart : editPart
      const part = inParts && partsBefore.length > 1 && asked && asked <= partsBefore.length ? asked : null
      const contextSignature = assistantContextSignature
      const previousHadOverride = base
        ? !!base.previousHadOverride
        : copyTarget !== "shared" && contentOverrides[copyTarget] !== undefined
      const historyLength = base ? base.request!.historyLength : again ? again.historyLength : assistantMessages.length
      // History is prior turns only — the new instruction is sent separately.
      // Cap what goes over the wire to the backend schema limits (40 msgs /
      // 8k chars each); the full history stays in local state for display.
      const history = cutLimit && !inParts ? [] : assistantMessages.slice(0, historyLength).slice(-20).map((m) => ({
        role: m.role,
        content: m.content.slice(0, 8000),
      }))
      const targetLimit = cutLimit ?? (inParts && !assistantConnectionId ? strictestTargetLimit : null)
      const request: AssistantRequestRecord = {
        instruction: trimmed, action, cutLimit, asParts, typed, quickAction, formatRules, editPart: part, selection, historyLength,
        aiSource: base?.request?.aiSource ?? again?.aiSource ?? assistantSource,
      }
      const shown = part ? base?.appliedParts?.[part - 1] : base?.appliedPostText
      const sent = base ? retryInstruction(trimmed, shown) : trimmed
      // The turn says which part it was about (a Retry's bubble already does).
      const turn = part && !base && !again
        ? `${bubble} · ${formatMessage({ id: "composer.assistant.part", defaultMessage: "Part {part}" }, { part })}`
        : bubble
      const session = assistantSessionRef.current
      const controller = new AbortController()
      assistantAbortRef.current = controller
      // An aborted request never settles (`apiRequest`): Stop ends the wait itself.
      const stopped = new Promise<never>((_, reject) => controller.signal.addEventListener(
        "abort", () => reject(new DOMException("Stopped", "AbortError")), { once: true },
      ))
      setAssistantMessages((m) => [...m, { role: "user", content: turn }])
      if (!cutLimit && !base && !again) setAssistantInput("")
      setAssistantBusy(true)
      try {
        const res = await Promise.race([stopped, assistantEdit({
          ai_source: request.aiSource,
          post_text: postBefore,
          instruction: sent,
          selected_text: selection || null,
          history,
          social_connection_id: assistantConnectionId,
          caller: auditCaller,
          ref_id: auditRefId,
          ...(cutLimit && !inParts ? {} : { reply_language: replyLanguage }),
          ...(typed ? { instruction_typed: true } : {}),
          ...(targetLimit ? { target_char_limit: targetLimit } : {}),
          ...(inParts ? { parts: partsBefore.map((part) => part.content) } : {}),
          ...(part ? { edit_part: part } : {}),
          ...(action ? { action } : {}),
          ...(quickAction ? { quick_action: quickAction } : {}),
          ...(formatRules ? { format_rules: true } : {}),
          ...(requestChannels.length ? { channels: requestChannels } : {}),
        }, controller.signal)])
        // Modal closed / copy switched / thread mode flipped / stopped while we were waiting — drop the result.
        if (
          controller.signal.aborted ||
          assistantSessionRef.current !== session ||
          activeCopySnapshotRef.current.target !== copyTarget ||
          assistantContextSnapshotRef.current !== contextSignature
        ) return
        const changed = !!res.new_parts?.length || res.new_post_text != null
        const note = [overLimitNote(res, cutLimit), changed && copyTarget === "shared" ? ownVersionNote() : ""]
          .filter(Boolean).join("\n\n")
        const toChat = res.needs_chat ? { continueAsk: trimmed } : {}
        const withNote = (text: string) => (note ? `${text}\n\n${note}` : text)
        if (res.new_parts?.length && uploadingRef.current) {
          setAssistantMessages((m) => [...m, { role: "assistant", content: waitUploadsLine() }])
        } else if (res.new_parts?.length) {
          writeParts(copyTarget, res.new_parts, res.part_sources)
          setAssistantMessages((m) => [...m, {
            role: "assistant",
            content: withNote(res.reply),
            prevPostText: postBefore,
            appliedPostText: res.new_parts![0],
            appliedParts: res.new_parts!,
            copyTarget,
            previousHadOverride,
            partsSnapshot,
            request,
            ...toChat,
          }])
        } else if (cutLimit && !inParts) {
          const working = res.new_post_text ?? postBefore
          if (res.new_post_text != null) setCopyContent(copyTarget, working)
          const reply =
            working.length <= cutLimit
              ? formatMessage(
                { id: "composer.assistant.cut_done", defaultMessage: "Cut to {length, plural, one {{length} character} other {{length} characters}}." },
                { length: working.length },
              )
              : formatMessage(
                { id: "composer.assistant.cut_over", defaultMessage: "Shortened to {length, plural, one {{length} character} other {{length} characters}} — couldn't get under {limit}." },
                { length: working.length, limit: cutLimit },
              )
          setAssistantMessages((m) => [...m, {
            role: "assistant",
            content: withNote(reply),
            prevPostText: postBefore,
            appliedPostText: working,
            copyTarget,
            previousHadOverride,
            request,
          }])
        } else if (res.new_post_text != null) {
          const applied = res.new_post_text
          setAssistantMessages((m) => [...m, {
            role: "assistant",
            content: withNote(res.reply),
            prevPostText: postBefore,
            appliedPostText: applied,
            copyTarget,
            previousHadOverride,
            request,
            ...toChat,
          }])
          setCopyContent(copyTarget, applied)
          setAssistantSelection("")
        } else {
          setAssistantMessages((m) => [...m, { role: "assistant", content: withNote(res.reply), ...toChat }])
        }
      } catch (e) {
        if (assistantSessionRef.current !== session) return
        // A 429/403 already surfaces the global upgrade dialog; just note it in
        // the thread. Other errors get a generic retry message. Either way the
        // bubble offers Retry: the same request, sent again.
        const content = controller.signal.aborted
          ? formatMessage({ id: "composer.assistant.stopped", defaultMessage: "Stopped." })
          : failureMessage(e)
        setAssistantMessages((m) => [...m, { role: "assistant", content, failed: { request, bubble: turn, retryOf }, neededCredits: assistantShortfall(e)?.needed }])
      } finally {
        if (assistantAbortRef.current === controller) assistantAbortRef.current = null
        if (assistantSessionRef.current === session) setAssistantBusy(false)
      }
    },
    [assistantBusy, assistantSource, assistantPart, isThread, assistantSelection, assistantMessages, activeCopyContent, activeCopyTarget, contentOverrides, assistantConnectionId, assistantContextSignature, setCopyContent, auditCaller, auditRefId, replyLanguage, formatMessage, copyParts, snapshot, writeParts, strictestTargetLimit, overLimitNote, ownVersionNote, failureMessage, requestChannels, waitForUploads, waitUploadsLine, planFirst],
  )

  // The input's text, sent: a thread starter ("Make a thread about…") asks for parts.
  const sendAssistantInput = useCallback(() => {
    const starter = assistantStarter
    if (planFirst() || (starter === "thread" && waitForUploads())) return
    setAssistantStarter(null)
    return runEdit({
      instruction: assistantInput, bubble: assistantInput.trim(), asParts: starter === "thread", typed: true,
    })
  }, [runEdit, assistantInput, assistantStarter, waitForUploads, planFirst])

  // Stop: the call in flight is dropped; its bubble offers Retry.
  const stopAssistant = useCallback(() => { assistantAbortRef.current?.abort() }, [])

  // Try again: the same request on the copy the edit started from, for another version.
  const retryAssistantEdit = useCallback((message: AssistantChatMessage) => {
    if (!message.request) return
    return runEdit({
      ...message.request,
      bubble: formatMessage({ id: "composer.assistant.try_again", defaultMessage: "Try again" }),
      retryOf: message,
    })
  }, [runEdit, formatMessage])

  // Adapt for each channel: one Adapt per channel the copy does not fit, each
  // written as that channel's own version and marked AI in its tab. Undone per
  // tab with "Use shared text"; one call (and its credits) per channel.
  const runAdaptEach = useCallback(async (targets: ConnectorResponse[], source: AiSource = assistantSource) => {
    if (assistantBusy || targets.length === 0 || planFirst() || waitForUploads()) return
    const session = assistantSessionRef.current
    const contextSignature = assistantContextSignature
    setAssistantMessages((m) => [...m, {
      role: "user",
      content: formatMessage({ id: "composer.assistant.adapt_each", defaultMessage: "Adapt for each channel" }),
    }])
    setAssistantBusy(true)
    const lines: string[] = []
    // The channels not adapted (a failure, or Stop and the ones after it): its Retry's.
    const notAdapted: ConnectorResponse[] = []
    let wrote = false
    let neededCredits: number | undefined
    // Stop ends the call in flight and the channels after it.
    const controller = new AbortController()
    assistantAbortRef.current = controller
    const stopped = new Promise<never>((_, reject) => controller.signal.addEventListener(
      "abort", () => reject(new DOMException("Stopped", "AbortError")), { once: true },
    ))
    try {
      for (const [index, connector] of targets.entries()) {
        if (controller.signal.aborted) break
        const parts = copyParts(connector.id).map((part) => part.content)
        const handle = accountLabel(connector)
        try {
          const res = await Promise.race([stopped, assistantEdit({
            ai_source: source,
            post_text: parts[0] ?? "",
            instruction: `Adapt this post for ${platformDisplayName(connector.platform)}.`,
            parts,
            action: "adapt",
            social_connection_id: connector.id,
            caller: auditCaller,
            ref_id: auditRefId,
            reply_language: replyLanguage,
          }, controller.signal)])
          if (assistantSessionRef.current !== session || assistantContextSnapshotRef.current !== contextSignature) return
          if (res.new_parts?.length && uploadingRef.current) {
            // The channels left would be dropped the same way: stop paying for them.
            lines.push(`${handle}: ${waitUploadsLine()}`)
            break
          }
          if (res.new_parts?.length) {
            writeParts(connector.id, res.new_parts, res.part_sources)
            setAiVersionIds((previous) => new Set([...previous, connector.id]))
            wrote = true
          }
          lines.push(`${handle}: ${res.reply}`)
        } catch (e) {
          if (assistantSessionRef.current !== session) return
          if (controller.signal.aborted) {
            lines.push(`${handle}: ${formatMessage({ id: "composer.assistant.stopped", defaultMessage: "Stopped." })}`)
            notAdapted.push(...targets.slice(index))
            break
          }
          lines.push(`${handle}: ${failureMessage(e)}`)
          neededCredits = assistantShortfall(e)?.needed ?? neededCredits
          notAdapted.push(connector)
        }
      }
      // Only when a version was written: a run stopped or failed before any says so alone.
      if (wrote) lines.push(formatMessage({
        id: "composer.assistant.adapt_each_note",
        defaultMessage: "Each new version is marked AI in its tab; Use shared text again there undoes it.",
      }))
      setAssistantMessages((m) => [...m, {
        role: "assistant",
        content: lines.join("\n\n"),
        ...(notAdapted.length ? { failed: { adaptEach: notAdapted, aiSource: source } } : {}),
        neededCredits,
      }])
    } finally {
      if (assistantAbortRef.current === controller) assistantAbortRef.current = null
      if (assistantSessionRef.current === session) setAssistantBusy(false)
    }
  }, [assistantBusy, assistantSource, assistantContextSignature, copyParts, writeParts, auditCaller, auditRefId, replyLanguage, failureMessage, formatMessage, waitForUploads, waitUploadsLine, planFirst])

  // Retry a failed or stopped call: its turn and error leave the thread, and the
  // same request goes again, as first sent (Adapt for each channel: the channels
  // it did not adapt).
  const retryFailedAssistant = useCallback((message: AssistantChatMessage) => {
    const failed = message.failed
    if (!failed || assistantBusy || planFirst()) return
    setAssistantMessages((m) => {
      const at = m.indexOf(message)
      if (at < 0) return m
      const from = at > 0 && m[at - 1].role === "user" ? at - 1 : at
      return [...m.slice(0, from), ...m.slice(at + 1)]
    })
    if (failed.adaptEach) return runAdaptEach(failed.adaptEach, failed.aiSource)
    const { instruction, action, cutLimit, asParts, typed, quickAction, formatRules, editPart } = failed.request
    return runEdit({
      instruction, action, cutLimit, asParts, typed, quickAction, formatRules, editPart, bubble: failed.bubble, retryOf: failed.retryOf, again: failed.request,
    })
  }, [assistantBusy, runEdit, runAdaptEach])

  const runAssistant = useCallback(
    // `displayText` is what shows in the chat as the user's turn; `instruction`
    // is what we actually send. They differ for quick actions (short label vs.
    // the full prompt). A Format / Fix grammar / Fix & format names its `quickAction`.
    (instruction: string, displayText?: string, quickAction?: QuickAction) =>
      runEdit({ instruction, bubble: (displayText ?? instruction).trim(), quickAction }),
    [runEdit],
  )

  // Improve / Make a thread / Adapt for this network: the button is the intent
  // (the server owns each action's prompt); the label is the user's turn.
  const runAssistantAction = useCallback((action: CopilotAction) => {
    const text = action === "thread" && !assistantPart ? activeCopyContent : assistantTargetText
    if (!text.trim()) return
    if (action === "improve") {
      runEdit({
        action, instruction: "Improve this post.",
        bubble: formatMessage({ id: "composer.assistant.action_improve", defaultMessage: "Improve" }),
      })
    } else if (action === "thread") {
      if (threadSplitBlocked) return
      runEdit({
        action, editPart: threadSplitPart, instruction: "Make this post a thread.",
        bubble: formatMessage({ id: "composer.assistant.action_thread", defaultMessage: "Make a thread" }),
      })
    } else if (assistantConnectionId && assistantAdaptNetwork) {
      runEdit({
        action, instruction: `Adapt this post for ${assistantAdaptNetwork}.`,
        bubble: formatMessage(
          { id: "composer.assistant.action_adapt", defaultMessage: "Adapt for {network}" },
          { network: assistantAdaptNetwork },
        ),
      })
    }
  }, [runEdit, activeCopyContent, assistantPart, assistantTargetText, threadSplitPart, threadSplitBlocked, assistantConnectionId, assistantAdaptNetwork, formatMessage])

  // Translate — one-shot edit, same path as the quick actions.
  const runAssistantTranslate = useCallback(
    (lang: { slug: string; name: string }) =>
      runAssistant(
        `Translate this post to ${lang.name}. Keep the meaning, formatting, and structure. Return only the translated post.`,
        formatMessage(
          { id: "studio.formatter.translate_to", defaultMessage: "Translate to {language}" },
          { language: languageDisplayName(intl, lang.slug, lang.name, { midSentence: true }) },
        ),
      ),
    [runAssistant, formatMessage, intl],
  )

  // Cut to a hard character limit, in ONE metered request (one billed call).
  // A single post gets three versions and the longest that fits; in thread mode
  // it is Shorten with N as each part's cap.
  const runAssistantCut = useCallback(
    /** `part`: the one part it shortens, null for all; unset: the picked one. */
    (limit: number, part: number | null = assistantPart) => {
      if (!(part ? assistantTargetText : activeCopyContent).trim()) return
      runEdit({
        instruction:
          (part
            ? `Shorten this part to at most ${limit} characters, then format it for readability. Keep the core message and voice.`
            : isThread
            ? `Shorten every part of this thread to at most ${limit} characters, then format it for readability. Keep the core message and voice.`
            : `Shorten this post to at most ${limit} characters, then format it for readability. Keep the core message and voice. Return only the shortened, formatted post.`),
        formatRules: true,
        bubble: formatMessage(
          { id: "composer.assistant.cut_request", defaultMessage: "Cut to {limit, plural, one {{limit} character} other {{limit} characters}}" },
          { limit },
        ),
        action: isThread ? "shorten" : undefined,
        cutLimit: limit,
        editPart: part,
      })
    },
    [runEdit, activeCopyContent, assistantPart, assistantTargetText, isThread, formatMessage],
  )

  // Revert the latest applied assistant edit (one level — the snapshot taken
  // right before that edit).
  const undoAssistantEdit = useCallback((msg: AssistantChatMessage) => {
    if (msg.prevPostText == null) return
    const target = msg.copyTarget ?? "shared"
    if (target !== activeCopySnapshotRef.current.target) return
    if (msg.partsSnapshot) {
      if (waitForUploads()) return
      restoreSnapshot(target, msg.partsSnapshot)
      return
    }
    if (target !== "shared" && !msg.previousHadOverride) {
      setContentOverrides((previous) => {
        const next = { ...previous }
        delete next[target]
        return next
      })
      return
    }
    setCopyContent(target, msg.prevPostText)
  }, [setCopyContent, restoreSnapshot, waitForUploads])

  // The message whose edit is currently "live" on the post — its Undo button is
  // shown. Hidden as soon as the user edits manually (content diverges) or
  // undoes, so Undo never overwrites a manual edit: a parts edit compares every
  // part (an edit to part 2 leaves part 1 alone), re-read on each thread change.
  const assistantUndoIndex = useMemo(() => {
    for (let i = assistantMessages.length - 1; i >= 0; i--) {
      const m = assistantMessages[i]
      if (m.prevPostText == null) continue
      if (m.copyTarget !== activeCopyTarget || m.appliedPostText !== activeCopyContent) return -1
      if (!m.appliedParts) return i
      const now = copyParts(activeCopyTarget).map((part) => part.content)
      return now.length === m.appliedParts.length && now.every((text, k) => text === m.appliedParts![k]) ? i : -1
    }
    return -1
    // livePartsRevision: the Original's thread parts live in a ref, bumped on each edit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assistantMessages, activeCopyContent, activeCopyTarget, copyParts, livePartsRevision])

  // The live edit's Keep · Undo · Try again bar in the editor: until it is kept
  // (or undone, edited by hand, or its copy left — then Undo is gone too).
  const assistantReviewIndex = assistantUndoIndex >= 0
    && assistantMessages[assistantUndoIndex]?.request
    && assistantMessages[assistantUndoIndex] !== assistantKept
    ? assistantUndoIndex
    : -1

  return {
    captureAssistantSelection, clearAssistantSelection, runAssistant, runAssistantTranslate,
    runAssistantCut, runAssistantAction, assistantAdaptNetwork, undoAssistantEdit, assistantUndoIndex,
    assistantPartTexts, assistantTargetText, threadSplitPart, threadSplitBlocked,
    sendAssistantInput, retryAssistantEdit, stopAssistant, retryFailedAssistant, runAdaptEach, assistantReviewIndex,
  }
}

/** The parts a snapshot holds for `target`: what a Try again starts from. */
function snapshotParts(
  snap: CopySnapshot,
  target: "shared" | string,
  copyParts: (target: "shared" | string) => PartInput[],
): PartInput[] {
  if (target === "shared") {
    return snap.isThread && snap.threadParts.length > 0
      ? snap.threadParts
      : [{ content: snap.content, mediaIds: snap.media.map((item) => item.id) }]
  }
  if (snap.partsOverride) return snap.partsOverride
  if (snap.contentOverride !== undefined) return [{ content: snap.contentOverride, mediaIds: [] }]
  // The account had no version of its own: it started from the Original.
  return copyParts("shared")
}

/** The schema's cap on an instruction (back/app/schemas/assistant.py). */
const INSTRUCTION_MAX = 3000

/** A Try again's instruction: the same ask, for a version unlike the one shown. */
export function retryInstruction(instruction: string, shown: string | undefined): string {
  const quoted = shown ? `\n\nTry again: write a different version from this one:\n"""\n${shown}\n"""` : ""
  const plain = "\n\nTry again: write a different version from your last one."
  return `${instruction}${quoted}`.length <= INSTRUCTION_MAX ? `${instruction}${quoted}`
    : `${instruction}${plain}`.slice(0, INSTRUCTION_MAX)
}

export function useComposerAssistantScope(ctx: ComposerVariantsStage) {
  const {
    setAssistantMessages, setAssistantInput, setAssistantBusy, setAssistantSelection, setAssistantPart,
    assistantSessionRef, assistantCopyTargetRef, assistantContextSignature,
  } = ctx

  // The assistant follows the selected copy and, for Original, the current
  // delivery set. Its conversation is scoped to that context so instructions
  // and Undo never become ambiguous after the destination plan changes.
  useEffect(() => {
    if (assistantCopyTargetRef.current === assistantContextSignature) return
    assistantCopyTargetRef.current = assistantContextSignature
    assistantSessionRef.current++
    setAssistantMessages([])
    setAssistantInput("")
    setAssistantBusy(false)
    setAssistantSelection("")
    setAssistantPart(null)
  }, [assistantContextSignature])

  return {
  }
}

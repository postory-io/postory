"use client"

import { useEffect, useLayoutEffect, useRef, useState } from "react"
import { ArrowUp, Loader2, MessageSquare, RotateCw, Square, Undo2, X } from "lucide-react"
import Markdown from "react-markdown"
import { useIntl } from "react-intl"
import { NextStepLabel } from "@/components/billing/plans/NextStepLabel"
import { useBuyCredits } from "@/components/billing/BillingLimitProvider"
import { useCreditReturnPath } from "@/components/billing/CreditReturnScope"
import { AGENT_MARKDOWN_COMPONENTS, REMARK_PLUGINS } from "@/components/chat/MarkdownMedia"
import { Button } from "@/components/ui/button"
import { PostAssistantActions, type CopilotActions } from "@/components/post/AssistantQuickActions"
import type { CopySnapshot } from "@/components/post/composerAssistantParts"
import { cn } from "@/lib/utils"
import type { AiSource, AssistantAction, AssistantMessage, QuickAction } from "@/services/assistant"
import type { LanguageItem } from "@/types/reference"
import type { ConnectorResponse } from "@/types/connector"

// The quick actions live in AssistantQuickActions; re-exported for their callers.
export { ASSISTANT_QUICK_ACTIONS, PostAssistantActions } from "@/components/post/AssistantQuickActions"

// Max characters the assistant instruction input accepts. Mirrors the backend
// `instruction` schema cap (back/app/schemas/assistant.py).
export const MAX_INSTRUCTION_LEN = 3000
// Only surface the character counter once the user gets close to the cap.
const COUNTER_VISIBLE_AT = MAX_INSTRUCTION_LEN - 300

/**
 * Local chat turn: the API shape plus Undo snapshots for messages whose edit
 * was applied to the post. Snapshots are stripped before sending as history.
 */
export type AssistantChatMessage = AssistantMessage & {
  prevPostText?: string
  appliedPostText?: string
  /** Copy version this edit belongs to (`shared` is the original post). */
  copyTarget?: "shared" | string
  /** Lets Undo restore inheritance instead of creating a redundant override. */
  previousHadOverride?: boolean
  /** A parts edit (thread mode or a copilot action): the copy as it was, for Undo. */
  partsSnapshot?: CopySnapshot
  /** The parts that edit wrote: a manual change to any of them hides its Undo. */
  appliedParts?: string[]
  /** What was asked for the applied edit: its Try again asks it once more. */
  request?: AssistantRequestRecord
  /** A call that failed or was stopped: its Retry sends it again — an Adapt for
   *  each channel run, for the channels it did not adapt (`adaptEach`). */
  failed?:
    | { request: AssistantRequestRecord; bubble: string; retryOf?: AssistantChatMessage; adaptEach?: undefined }
    | { adaptEach: ConnectorResponse[]; aiSource?: AiSource; request?: undefined }
  /** A call refused for credits: how many are short, for its Buy credits. */
  neededCredits?: number
  /** The assistant could not do it here: the ask its Continue in chat takes along. */
  continueAsk?: string
}

/** One applied edit's request, as Try again sends it again. */
export interface AssistantRequestRecord {
  aiSource?: AiSource
  instruction: string
  action?: AssistantAction
  cutLimit?: number
  /** Sent as parts with no action (a starter's thread). */
  asParts?: boolean
  /** The user's own typed text, not a one-tap command: replied in its own language. */
  typed?: boolean
  /** Format / Fix grammar / Fix & format: the server adds the user's format rules. */
  quickAction?: QuickAction
  /** The user's format rules without a quick action (Cut's "then format it"). */
  formatRules?: boolean
  /** The one part (1-based) it was about; null for the whole copy. */
  editPart?: number | null
  /** The selection it changed ("" for the whole copy). */
  selection: string
  /** The conversation turns before it (its history). */
  historyLength: number
}

/**
 * Below 1280px the composer has no room for a third column, so the assistant
 * is a bottom drawer there (the preview keeps its place); from 1280px it is the
 * middle column.
 */
export function useAssistantDrawer() {
  return useMediaMatch("(max-width: 1279px)")
}

function useMediaMatch(query: string) {
  const [matches, setMatches] = useState(false)
  useEffect(() => {
    const mql = window.matchMedia(query)
    const onChange = () => setMatches(mql.matches)
    onChange()
    mql.addEventListener("change", onChange)
    return () => mql.removeEventListener("change", onChange)
  }, [query])
  return matches
}

interface PostAssistantPanelProps {
  messages: AssistantChatMessage[]
  busy: boolean
  input: string
  onInputChange: (value: string) => void
  /** Send the current free-text input. */
  onSend: () => void
  onQuickAction: (instruction: string, label: string, quickAction: QuickAction) => void
  /** Quick actions are pointless on an empty post — they'd burn quota. */
  quickActionsDisabled: boolean
  /** Languages for the Translate dropdown (from reference data). */
  languages: LanguageItem[]
  /** Shorten the post to at most `limit` characters (with verify/retry). */
  onCut: (limit: number) => void
  /** Translate the whole post to the chosen language. */
  onTranslate: (lang: { slug: string; name: string }) => void
  /** The post-textarea selection being targeted, if any. */
  selection: string
  onClearSelection: () => void
  /** Index of the message whose applied edit is undoable right now (-1 = none). */
  undoIndex: number
  onUndo: (msg: AssistantChatMessage) => void
  /** Desktop: Enter sends (Shift+Enter = newline). Mobile: Enter = newline. */
  sendOnEnter: boolean
  /** Focus the input on mount (desktop only — keyboard pop is jarring in the drawer). */
  autoFocus?: boolean
  /** Drawer: fixed-height scrolling list. Column: fill the flex parent. */
  inDrawer?: boolean
  /** Render quick actions as icon+label chips (roomy layouts). Default keeps
   *  the icon-only chips the narrow modal column needs. */
  showLabels?: boolean
  /** Improve / Make a thread / Adapt chips; absent where the host has no copilot. */
  copilot?: CopilotActions
  /** Override the empty-thread hint text. */
  emptyHint?: string
  /** Where the quick-action chips sit relative to the thread. */
  actionsPlacement?: "top" | "bottom"
  /**
   * Replaces the panel's own textarea AND its quick-action strip (a host's own
   * composer, e.g. the chat's `ChatInput`).
   */
  composer?: React.ReactNode
  /** The host's context-aware suggestion chips, above the quick actions. */
  suggestions?: React.ReactNode
  /** Bumped by the host to focus the input, caret at its end (a starter filled it). */
  focusSignal?: number
  /** While busy, the send button stops the call. */
  onStop?: () => void
  /** A failed or stopped call's bubble offers Retry. */
  onRetry?: (msg: AssistantChatMessage) => void
  /** The bubble of an ask only the chat can do offers Continue in chat. */
  onContinueInChat?: (ask: string) => void
}


/**
 * The assistant chat body — quick actions, message list, selection chip, and
 * input. Rendered inside either the desktop inline column or the mobile
 * bottom drawer by CreatePostModal.
 */
export function PostAssistantPanel({
  messages,
  busy,
  input,
  onInputChange,
  onSend,
  onQuickAction,
  quickActionsDisabled,
  languages,
  onCut,
  onTranslate,
  selection,
  onClearSelection,
  undoIndex,
  onUndo,
  sendOnEnter,
  autoFocus = false,
  inDrawer = false,
  showLabels = false,
  copilot,
  emptyHint,
  actionsPlacement = "top",
  composer,
  suggestions,
  focusSignal = 0,
  onStop,
  onRetry,
  onContinueInChat,
}: PostAssistantPanelProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const { openBuyCredits } = useBuyCredits()
  const returnPath = useCreditReturnPath()
  const scrollRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  // Keep the chat scrolled to the latest message (also on mount, so reopening
  // the panel with an existing conversation lands at the bottom).
  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [messages, busy])

  // Auto-grow the input up to a max height, then scroll internally.
  useLayoutEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = "auto"
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`
    el.style.overflowY = el.scrollHeight > 160 ? "auto" : "hidden"
    // sendOnEnter tracks the host's desktop/mobile branch: it flips when the
    // layout swaps panes, and the textarea must be re-measured at its new width
    // (a first paint at ~0 width otherwise leaves a stale 160px inline height).
  }, [input, sendOnEnter])

  useEffect(() => {
    if (autoFocus) inputRef.current?.focus()
  }, [autoFocus])

  useEffect(() => {
    const el = inputRef.current
    if (!focusSignal || !el) return
    el.focus()
    el.setSelectionRange(el.value.length, el.value.length)
  }, [focusSignal])

  const quickActions = (
    <PostAssistantActions
      busy={busy}
      quickActionsDisabled={quickActionsDisabled}
      languages={languages}
      onQuickAction={onQuickAction}
      onCut={onCut}
      onTranslate={onTranslate}
      showLabels={showLabels}
      copilot={copilot}
    />
  )

  return (
    <>
      {suggestions && <div className="flex shrink-0 flex-col gap-2 pb-2 empty:hidden">{suggestions}</div>}
      {!composer && actionsPlacement === "top" && <div className="pb-2">{quickActions}</div>}

      {/* Ephemeral message list. */}
      <div
        ref={scrollRef}
        className={cn(
          "space-y-2 overflow-y-auto py-2",
          // Drawer: hug content up to a cap so an empty chat stays compact and
          // the post remains visible behind it. Column: fill the flex parent.
          inDrawer ? "max-h-[45dvh]" : "flex-1 lg:min-h-0",
        )}
      >
        {messages.length === 0 && !busy && (
          <p className="text-xs text-muted-foreground">
            {emptyHint ??
              (actionsPlacement === "top"
                ? formatMessage({ id: "composer.assistant.empty_hint_above", defaultMessage: "Use a quick action above, or ask me to rewrite, shorten, or fix your post. Select text in the post to change just that part." })
                : formatMessage({ id: "composer.assistant.empty_hint_below", defaultMessage: "Use a quick action below, or ask me to rewrite, shorten, or fix your post. Select text in the post to change just that part." }))}
          </p>
        )}
        {messages.map((m, i) =>
          m.role === "user" ? (
            // User message — right-aligned muted bubble (same as chat).
            <div key={i} className="flex w-full justify-end">
              <div className="max-w-[90%] rounded-xl bg-muted px-3 py-2 text-foreground">
                <p className="whitespace-pre-wrap break-words text-sm">{m.content}</p>
              </div>
            </div>
          ) : (
            // Assistant message — left-aligned, no background (same as chat).
            <div key={i} className="flex w-full flex-col items-start">
              <div className="max-w-full px-0 py-0.5 text-foreground">
                <div className="prose prose-sm dark:prose-invert max-w-none text-sm [&_*:first-child]:mt-0 [&_*:last-child]:mb-0">
                  <Markdown remarkPlugins={REMARK_PLUGINS} components={AGENT_MARKDOWN_COMPONENTS}>{m.content}</Markdown>
                </div>
              </div>
              {i === undoIndex && (
                <button
                  type="button"
                  onClick={() => onUndo(m)}
                  className="mt-0.5 flex items-center gap-1 rounded-md py-0.5 text-xs text-muted-foreground hover:text-foreground"
                >
                  <Undo2 className="size-3" />
                  {formatMessage({ id: "composer.assistant.undo", defaultMessage: "Undo" })}
                </button>
              )}
              {m.neededCredits !== undefined && i === messages.length - 1 && !busy && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="my-1"
                  onClick={() => openBuyCredits({ neededCredits: m.neededCredits, returnPath })}
                >
                  <NextStepLabel />
                </Button>
              )}
              {m.continueAsk && onContinueInChat && i === messages.length - 1 && !busy && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="my-1 gap-1.5"
                  data-testid="assistant-continue-in-chat"
                  onClick={() => onContinueInChat(m.continueAsk!)}
                >
                  <MessageSquare className="size-4" aria-hidden="true" />
                  {formatMessage({ id: "composer.assistant.continue_in_chat", defaultMessage: "Continue in chat" })}
                </Button>
              )}
              {m.failed && onRetry && i === messages.length - 1 && !busy && (
                <button
                  type="button"
                  data-testid="assistant-retry"
                  onClick={() => onRetry(m)}
                  className="mt-0.5 flex items-center gap-1 rounded-md py-0.5 text-xs text-muted-foreground hover:text-foreground"
                >
                  <RotateCw className="size-3" />
                  {formatMessage({ id: "composer.assistant.retry", defaultMessage: "Retry" })}
                </button>
              )}
            </div>
          ),
        )}
        {busy && (
          <div className="flex w-full justify-start px-0 py-0.5 text-sm text-muted-foreground">
            <span className="shimmer-text">{formatMessage({ id: "composer.assistant.working", defaultMessage: "Working…" })}</span>
          </div>
        )}
      </div>

      {/* Selection context chip — X clears the selection. */}
      {selection && (
        <div className="mb-1.5 flex shrink-0 items-center gap-1.5 rounded-md bg-accent/10 px-2 py-1 text-xs text-muted-foreground">
          <span className="shrink-0 font-medium text-foreground">{formatMessage({ id: "composer.assistant.editing_selection", defaultMessage: "Editing selection:" })}</span>
          <span className="min-w-0 flex-1 truncate">{selection}</span>
          <button
            type="button"
            onClick={onClearSelection}
            aria-label={formatMessage({ id: "composer.assistant.clear_selection", defaultMessage: "Clear selection" })}
            className="shrink-0 rounded-sm p-0.5 text-muted-foreground hover:bg-accent/20 hover:text-foreground"
          >
            <X className="size-3.5" />
          </button>
        </div>
      )}

      {composer && <div className="shrink-0 pt-1">{composer}</div>}

      {/* Input pinned at the bottom — chat-style card: auto-growing textarea +
          accent send button. */}
      {!composer && <form
        onSubmit={(e) => {
          e.preventDefault()
          onSend()
        }}
        className="shrink-0 pt-1"
      >
        <div className="overflow-hidden rounded-xl border border-border bg-card transition-colors focus-within:border-muted-foreground/40">
          <textarea
            ref={inputRef}
            value={input}
            onChange={(e) => onInputChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && sendOnEnter) {
                e.preventDefault()
                onSend()
              }
            }}
            placeholder={formatMessage({ id: "composer.assistant.input_placeholder", defaultMessage: "Ask the assistant…" })}
            disabled={busy}
            rows={1}
            maxLength={MAX_INSTRUCTION_LEN}
            className="w-full resize-none bg-transparent px-3 pt-2.5 pb-1 text-sm text-foreground outline-none placeholder:text-muted-foreground disabled:opacity-60"
          />
          <div className="flex items-center justify-between px-2 pb-2">
            {input.length >= COUNTER_VISIBLE_AT ? (
              <span
                className={cn(
                  "pl-1 text-xs tabular-nums",
                  input.length >= MAX_INSTRUCTION_LEN
                    ? "font-medium text-block-text"
                    : "text-muted-foreground",
                )}
              >
                {input.length >= MAX_INSTRUCTION_LEN
                  ? formatMessage(
                    { id: "composer.assistant.max_reached", defaultMessage: "Maximum {max, plural, one {# character} other {# characters}} reached" },
                    { max: MAX_INSTRUCTION_LEN },
                  )
                  : <span className="ltr-run">{`${intl.formatNumber(input.length)} / ${intl.formatNumber(MAX_INSTRUCTION_LEN)}`}</span>}
              </span>
            ) : (
              <span />
            )}
            {busy && onStop ? (
              <Button
                type="button"
                variant="outline"
                size="icon-sm"
                data-testid="assistant-stop"
                onClick={onStop}
                aria-label={formatMessage({ id: "composer.assistant.stop", defaultMessage: "Stop" })}
              >
                <Square className="size-3.5 fill-current" />
              </Button>
            ) : <Button
              type="submit"
              variant="accent"
              size="icon-sm"
              disabled={busy || !input.trim()}
              aria-label={formatMessage({ id: "composer.assistant.send", defaultMessage: "Send" })}
            >
              {busy ? (
                <Loader2 className="size-4 animate-spin" />
              ) : (
                <ArrowUp className="size-4" strokeWidth={2} />
              )}
            </Button>}
          </div>
        </div>
      </form>}

      {!composer && actionsPlacement === "bottom" && <div className="pt-2">{quickActions}</div>}
    </>
  )
}

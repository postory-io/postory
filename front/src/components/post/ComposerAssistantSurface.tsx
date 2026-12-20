"use client"

import { X } from "lucide-react"
import dynamic from "next/dynamic"
import { GradientAiIcon } from "@/components/ui/gradient-ai-icon"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { Drawer, DrawerContent, DrawerHeader, DrawerTitle } from "@/components/ui/drawer"
import { PostAssistantPanel } from "@/components/post/PostAssistantPanel"
import { AssistantPartPicker } from "@/components/post/AssistantPartPicker"
import { AssistantSuggestionChips } from "@/components/post/AssistantSuggestionChips"
import type { ComposerView } from "@/components/post/composerContext"
import type { ComposerOpenInChat } from "@/components/post/useComposerOpenInChat"
import { Hint } from "@/components/ui/tooltip"

const AssistantSourceSelect = dynamic(() => import("./AssistantSourceSelect").then((m) => m.AssistantSourceSelect))

export function ComposerAssistantSurface({ c, openInChat }: { c: ComposerView; openInChat: ComposerOpenInChat }) {
  const {
    referenceData, isMobile, assistantOpen, setAssistantOpen, assistantMessages,
    assistantInput, setAssistantInput, assistantBusy, assistantSelection, assistantDrawer,
    clearAssistantSelection, runAssistant, runAssistantTranslate, runAssistantCut,
    undoAssistantEdit, assistantUndoIndex, displayedContent, assistantTargetHandle,
    assistantPart, assistantPartTexts, assistantTargetText, threadSplitPart, threadSplitBlocked,
    runAssistantAction, assistantAdaptNetwork, sendAssistantInput, assistantFocusSignal, assistantReviewIndex,
    stopAssistant, retryFailedAssistant, assistantSource, setAssistantSource,
  } = c
  const { formatMessage } = useIntl()
  const title = formatMessage({ id: "composer.account.ai_assistant", defaultMessage: "AI assistant" })
  const scope = assistantTargetHandle
    ? formatMessage(
        { id: "composer.assistant.editing_version", defaultMessage: "Editing {handle}'s version" },
        { handle: assistantTargetHandle },
      )
    : null
  const copilot = {
    onAction: runAssistantAction, adaptNetwork: assistantAdaptNetwork,
    splitPart: assistantPartTexts.length > 1 ? threadSplitPart : null, splitBlocked: threadSplitBlocked,
  }
  const nothingToEdit = !(assistantPart ? assistantTargetText : displayedContent).trim()
  const suggestions = <><AssistantPartPicker c={c} /><AssistantSuggestionChips c={c} /></>
  const sourceControl = !!referenceData?.modelSections?.length && (
    <AssistantSourceSelect value={assistantSource} onChange={setAssistantSource} disabled={assistantBusy} />
  )

  return (
    <>
      {/* ASSISTANT (from 1280px) — the ephemeral AI chat, a middle column
          between the editor and the preview (the modal places it). Below
          1280px it is a bottom drawer instead (after this block), the
          preview staying in sight. Works on a single post and a thread. */}
      {assistantOpen && !assistantDrawer && (
        <div className="flex h-full min-h-0 flex-col" data-testid="composer-assistant">
          <div className="flex items-center justify-between pb-2 shrink-0">
            <span className="flex min-w-0 items-center gap-1.5 text-sm font-semibold">
              <GradientAiIcon />
              <span className="shrink-0 whitespace-nowrap">{title}</span>
              {scope && (
                <Hint content={scope} clipped>
                  <span data-testid="composer-assistant-scope" className="min-w-0 truncate text-xs font-normal text-muted-foreground">
                    {scope}
                  </span>
                </Hint>
              )}
            </span>
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => setAssistantOpen(false)}
              aria-label={formatMessage({ id: "composer.assistant.close", defaultMessage: "Close assistant" })}
            >
              <X className="size-4" />
            </Button>
          </div>
          {sourceControl}
          <PostAssistantPanel
            messages={assistantMessages}
            busy={assistantBusy}
            input={assistantInput}
            onInputChange={setAssistantInput}
            onSend={() => { void sendAssistantInput() }}
            onQuickAction={runAssistant}
            quickActionsDisabled={nothingToEdit}
            languages={referenceData?.translations ?? []}
            onCut={runAssistantCut}
            onTranslate={runAssistantTranslate}
            selection={assistantSelection}
            onClearSelection={clearAssistantSelection}
            undoIndex={assistantReviewIndex >= 0 ? -1 : assistantUndoIndex}
            onUndo={undoAssistantEdit}
            sendOnEnter
            autoFocus
            copilot={copilot}
            suggestions={suggestions}
            focusSignal={assistantFocusSignal}
            onStop={stopAssistant}
            onRetry={(message) => { void retryFailedAssistant(message) }}
            onContinueInChat={(ask) => { void openInChat.start("assistant", ask) }}
          />
        </div>
      )}

      {/* ASSISTANT DRAWER (below 1280px) — bottom sheet over the modal so the
          chat gets a bounded, scrollable list and a reachable input. Closing the drawer keeps the conversation; only closing
          the modal wipes it. */}
      <Drawer
        open={assistantOpen && assistantDrawer}
        onOpenChange={(o) => {
          if (!o) setAssistantOpen(false)
        }}
      >
        <DrawerContent>
          <DrawerHeader className="flex flex-row items-center justify-between gap-2 px-4 pb-2 pt-0 text-left">
            <DrawerTitle className="flex min-w-0 items-center gap-1.5 text-sm font-semibold">
              <GradientAiIcon />
              <span className="shrink-0 whitespace-nowrap">{title}</span>
              {scope && (
                <Hint content={scope} clipped>
                  <span data-testid="composer-assistant-scope" className="min-w-0 truncate text-xs font-normal text-muted-foreground">
                    {scope}
                  </span>
                </Hint>
              )}
            </DrawerTitle>
            {/* A visible close: swipe, overlay tap or Esc alone are easy to miss on a phone. */}
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => setAssistantOpen(false)}
              aria-label={formatMessage({ id: "composer.assistant.close", defaultMessage: "Close assistant" })}
              className="shrink-0"
            >
              <X className="size-4" />
            </Button>
          </DrawerHeader>
          <div className="flex flex-col px-4 pb-4">
            {sourceControl}
            <PostAssistantPanel
              messages={assistantMessages}
              busy={assistantBusy}
              input={assistantInput}
              onInputChange={setAssistantInput}
              onSend={() => { void sendAssistantInput() }}
              onQuickAction={runAssistant}
              quickActionsDisabled={nothingToEdit}
              languages={referenceData?.translations ?? []}
              onCut={runAssistantCut}
              onTranslate={runAssistantTranslate}
              selection={assistantSelection}
              onClearSelection={clearAssistantSelection}
              undoIndex={assistantReviewIndex >= 0 ? -1 : assistantUndoIndex}
              onUndo={undoAssistantEdit}
              sendOnEnter={!isMobile}
              inDrawer
              copilot={copilot}
              suggestions={suggestions}
              focusSignal={assistantFocusSignal}
              onStop={stopAssistant}
              onRetry={(message) => { void retryFailedAssistant(message) }}
            onContinueInChat={(ask) => { void openInChat.start("assistant", ask) }}
            />
          </div>
        </DrawerContent>
      </Drawer>
    </>
  )
}

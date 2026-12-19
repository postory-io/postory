"use client"

import { Check, RotateCcw, Undo2 } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { GradientAiIcon } from "@/components/ui/gradient-ai-icon"
import type { ComposerView } from "@/components/post/composerContext"

/**
 * Over the editor while an assistant edit is live in it: Keep it, Undo it, or
 * Try again (the same ask once more, from the text it started from). Gone once
 * kept, undone or edited by hand.
 */
export function AssistantResultBar({ c }: { c: ComposerView }) {
  const { formatMessage } = useIntl()
  const {
    assistantReviewIndex, assistantMessages, assistantBusy, setAssistantKept, undoAssistantEdit,
    retryAssistantEdit,
  } = c
  const message = assistantReviewIndex >= 0 ? assistantMessages[assistantReviewIndex] : null
  if (!message) return null
  return (
    <div
      role="status"
      data-testid="assistant-result-bar"
      className="flex flex-wrap items-center gap-2 rounded-lg border border-spot-text/40 bg-accent/5 px-2.5 py-1.5 text-xs"
    >
      <span className="flex min-w-0 flex-1 items-center gap-1.5 font-medium text-ink">
        <GradientAiIcon />
        {formatMessage({ id: "composer.assistant.result_applied", defaultMessage: "AI changed this text" })}
      </span>
      <Button
        type="button" size="sm" variant="accent" className="h-7 gap-1 px-2 text-xs"
        data-testid="assistant-result-keep" disabled={assistantBusy}
        onClick={() => setAssistantKept(message)}
      >
        <Check className="size-3.5" />
        {formatMessage({ id: "composer.assistant.keep", defaultMessage: "Keep" })}
      </Button>
      <Button
        type="button" size="sm" variant="outline" className="h-7 gap-1 px-2 text-xs"
        data-testid="assistant-result-undo" disabled={assistantBusy}
        onClick={() => undoAssistantEdit(message)}
      >
        <Undo2 className="size-3.5" />
        {formatMessage({ id: "composer.assistant.undo", defaultMessage: "Undo" })}
      </Button>
      <Button
        type="button" size="sm" variant="outline" className="h-7 gap-1 px-2 text-xs"
        data-testid="assistant-result-retry" disabled={assistantBusy}
        onClick={() => { void retryAssistantEdit(message) }}
      >
        <RotateCcw className="size-3.5" />
        {formatMessage({ id: "composer.assistant.try_again", defaultMessage: "Try again" })}
      </Button>
    </div>
  )
}

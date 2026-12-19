"use client"

import { Link2, ListOrdered, PenLine, Scissors, Shuffle, SpellCheck, Wand } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import type { AssistantSuggestion } from "@/components/post/useComposerAssistantFlow"
import type { ComposerView } from "@/components/post/composerContext"
import { Hint } from "@/components/ui/tooltip"
import { accountLabel } from "@/lib/platformNames"

const ICONS = {
  write_about: PenLine,
  from_link: Link2,
  thread_about: ListOrdered,
  selection_rewrite: Wand,
  selection_shorten: Scissors,
  selection_fix: SpellCheck,
  adapt_each: Shuffle,
} as const

/** What a selection chip asks the model (the selection goes with it). */
const SELECTION_INSTRUCTIONS = {
  selection_rewrite: "Rewrite only the selected text so it reads better. Keep its meaning and the author's voice.",
  selection_shorten: "Shorten only the selected text. Keep its meaning and the author's voice.",
  selection_fix: "Fix spelling, grammar and punctuation in the selected text only.",
} as const

/**
 * The assistant column's context-aware chips, above its actions: starters on an
 * empty post (they fill the input for the user to finish), actions on the
 * selected text, and "Adapt for each channel" when the copy does not fit some.
 */
export function AssistantSuggestionChips({ c }: { c: ComposerView }) {
  const { formatMessage } = useIntl()
  const {
    assistantSuggestionKinds, assistantBusy, setAssistantInput, setAssistantStarter, setAssistantFocusSignal,
    runAssistant, runAdaptEach, misfitConnectors,
  } = c
  if (assistantSuggestionKinds.length === 0) return null

  const labels: Record<AssistantSuggestion, string> = {
    write_about: formatMessage({ id: "composer.assistant.suggest_write_about", defaultMessage: "Write a post about…" }),
    from_link: formatMessage({ id: "composer.assistant.suggest_from_link", defaultMessage: "Post from a link" }),
    thread_about: formatMessage({ id: "composer.assistant.suggest_thread", defaultMessage: "Make a thread" }),
    selection_rewrite: formatMessage({ id: "composer.assistant.suggest_selection_rewrite", defaultMessage: "Rewrite selection" }),
    selection_shorten: formatMessage({ id: "composer.assistant.suggest_selection_shorten", defaultMessage: "Shorten selection" }),
    selection_fix: formatMessage({ id: "composer.assistant.suggest_selection_fix", defaultMessage: "Fix selection" }),
    adapt_each: formatMessage({ id: "composer.assistant.adapt_each", defaultMessage: "Adapt for each channel" }),
  }
  const starters = {
    write_about: formatMessage({ id: "composer.assistant.starter_write_about", defaultMessage: "Write a post about " }),
    from_link: formatMessage({ id: "composer.assistant.starter_from_link", defaultMessage: "Write a post from this link: " }),
    thread_about: formatMessage({ id: "composer.assistant.starter_thread", defaultMessage: "Write a thread about " }),
  }
  const adaptTitle = formatMessage(
    { id: "composer.assistant.adapt_each_hint", defaultMessage: "Writes its own version for {handles}" },
    { handles: misfitConnectors.map((item) => accountLabel(item)).join(", ") },
  )

  const pick = (kind: AssistantSuggestion) => {
    if (kind === "write_about" || kind === "from_link" || kind === "thread_about") {
      setAssistantInput(starters[kind])
      setAssistantStarter(kind === "thread_about" ? "thread" : "post")
      setAssistantFocusSignal((value) => value + 1)
    } else if (kind === "adapt_each") {
      void runAdaptEach(misfitConnectors)
    } else {
      void runAssistant(SELECTION_INSTRUCTIONS[kind], labels[kind])
    }
  }

  return (
    <div className="flex flex-wrap gap-1.5" data-testid="assistant-suggestions">
      {assistantSuggestionKinds.map((kind) => {
        const Icon = ICONS[kind]
        return (
          <Hint key={kind} content={kind === "adapt_each" ? adaptTitle : null} wrapperClassName="min-w-0">
            <Button
              variant="outline"
              size="sm"
              data-testid={`assistant-suggestion-${kind}`}
              disabled={assistantBusy}
              onClick={() => pick(kind)}
              className="h-7 min-w-0 gap-1.5 border-spot-text/40 px-2 text-xs"
            >
              <Icon className="size-4 shrink-0" />
              <span className="truncate">{labels[kind]}</span>
            </Button>
          </Hint>
        )
      })}
    </div>
  )
}

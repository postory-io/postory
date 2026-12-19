"use client"

import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { Hint } from "@/components/ui/tooltip"
import type { ComposerView } from "@/components/post/composerContext"
import { cn } from "@/lib/utils"

/** The most of a part's text its chip's hint shows. */
const HINT_CHARS = 80

/**
 * What the assistant works on when the post has several parts (a thread, comments):
 * all of them, or one — every action and typed ask then changes that part alone, and
 * its card is outlined in the editor.
 */
export function AssistantPartPicker({ c }: { c: ComposerView }) {
  const { formatMessage } = useIntl()
  const { assistantPart, setAssistantPart, assistantPartTexts, assistantBusy, threadingAllowed } = c
  if (assistantPartTexts.length < 2 || !threadingAllowed) return null

  const chip = (part: number | null, label: string, hint: string | null) => (
    <Hint key={part ?? "all"} content={hint}>
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-pressed={assistantPart === part}
        disabled={assistantBusy}
        onClick={() => setAssistantPart(part)}
        className={cn(
          "h-7 px-2 text-xs pointer-coarse:h-11",
          assistantPart === part && "border-spot-text bg-spot/10 text-spot-text hover:bg-spot/15 hover:text-spot-text",
        )}
      >
        {label}
      </Button>
    </Hint>
  )

  return (
    <div
      role="group"
      data-testid="assistant-part-picker"
      aria-label={formatMessage({ id: "composer.assistant.part_picker", defaultMessage: "What the assistant edits" })}
      // 25 parts at most: two rows in view, the rest scrolls.
      className="flex max-h-[4.5rem] flex-wrap gap-1.5 overflow-y-auto pointer-coarse:max-h-24"
    >
      {chip(null, formatMessage({ id: "composer.assistant.part_all", defaultMessage: "All parts" }), null)}
      {assistantPartTexts.map((text, index) => {
        const start = text.trim().replace(/\s+/g, " ")
        return chip(
          index + 1,
          formatMessage({ id: "composer.assistant.part", defaultMessage: "Part {part}" }, { part: index + 1 }),
          start ? (start.length > HINT_CHARS ? `${start.slice(0, HINT_CHARS).trimEnd()}…` : start) : null,
        )
      })}
    </div>
  )
}

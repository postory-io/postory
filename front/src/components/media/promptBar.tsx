"use client"

import type { ReactNode, RefObject } from "react"
import { useIntl } from "react-intl"

import { ElementMenu } from "@/components/elements/ElementMenu"
import type { useComposerElements } from "@/components/elements/useComposerElements"
import { GLASS_BOX } from "@/components/chat/composer/glass"
import { ElementsControl } from "@/components/elements/ElementsControl"
import { SkillTextarea } from "@/components/skills/InlineSkillText"
import { SkillsControl } from "@/components/skills/SkillsControl"
import type { DialogSkills } from "@/components/skills/useDialogSkills"
import { cn } from "@/lib/utils"

export { AttachMenu, THUMB, THUMB_REMOVE, type AttachSource } from "./attachMenu"

type ComposerElements = ReturnType<typeof useComposerElements>

/**
 * The Generate image and Generate video windows' one look (the image
 * window "should look like the video one"): the same header, a scrolling body with the models
 * beside their settings, and a footer holding the status line and the prompt bar — the photos,
 * the words and the big Generate button with its price under it.
 */

/** A phone's drawer: the body scrolls, the footer stays. */
export const AI_WINDOW_MOBILE = "flex min-h-0 flex-1 flex-col overflow-hidden px-0 pb-0"
export const AI_HEADER = "shrink-0 gap-1 px-4 pb-2 pt-2 text-left md:px-7 md:pr-14 md:pt-6 short:flex-row short:items-baseline short:gap-3 short:pb-1 short:pt-0"
export const AI_TITLE = "font-display text-xl font-title tracking-tight md:text-2xl"
export const AI_BODY = "min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-5 pt-4 md:px-7 short:pt-1"
export const AI_FOOTER = "shrink-0 border-t border-line2 px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3 md:px-7 md:pb-5 md:pt-3"
/** The result's buttons (Download / Edit / Done), right-aligned, full width each on a phone. */
export const AI_RESULT_ACTIONS = "flex flex-wrap items-center justify-end gap-2 max-md:[&>*]:flex-1"

/** The models (left, a little wider) beside the chosen model's settings. */
export const AI_SETTINGS_GRID = "m-0 grid min-w-0 gap-x-8 gap-y-4 border-0 p-0 md:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]"

/** The prompt bar: the composer's glass box, its words beside the big button. */
export const PROMPT_BAR = cn(GLASS_BOX, "flex flex-col gap-3 rounded-[20px] p-3 md:flex-row md:items-stretch")
/** The bar's big button: the height of the bar, its price under its word. */
export const PROMPT_ACTION = "h-auto min-h-14 flex-col gap-0.5 rounded-2xl px-5 py-2.5 text-[15px] md:h-full"
/** The bar's words: no box of their own, the bar is the box. */
export const PROMPT_TEXT = "min-h-16 w-full min-w-0 resize-none bg-transparent px-1 py-1 text-base leading-6 text-ink outline-none placeholder:text-faint disabled:opacity-50 md:text-[15px]"
/** A tile for an optional input (a reference video, reference photos): the "+" tile's square, dashed. */
export const OPTIONAL_TILE = "inline-flex size-16 cursor-pointer items-center justify-center rounded-xl border border-dashed border-glass-line text-dim outline-none transition-colors hover:bg-glass-chip hover:text-ink focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 data-[state=open]:bg-glass-chip"
/** One tile with its caption under it ("Start", "Photo 1", "Elements"). */
export function Captioned({ caption, children }: { caption: string; children: ReactNode }) {
  return (
    <span className="flex w-16 shrink-0 flex-col items-center gap-1">
      {children}
      <span className="w-full text-center text-[11px] leading-[13px] text-faint">{caption}</span>
    </span>
  )
}

/**
 * The bar's words, both windows: `@name` elements lit in them and the `@` menu that puts
 * one in (the chat composer's), no box of their own.
 */
export function PromptWords({ textareaRef, elements, id, testId, label, value, onChange, max, disabled, placeholder }: {
  textareaRef: RefObject<HTMLTextAreaElement | null>
  elements: ComposerElements
  id: string
  testId: string
  label: string
  value: string
  onChange: (value: string) => void
  max: number
  disabled?: boolean
  placeholder: string
}) {
  return (
    <div className="min-w-0 flex-1">
      <SkillTextarea
        textareaRef={textareaRef}
        elementSlugs={elements.slugs}
        elementItems={elements.items}
        className={PROMPT_TEXT}
        id={id}
        data-testid={testId}
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        maxLength={max}
        rows={3}
        disabled={disabled}
        placeholder={placeholder}
      />
      <ElementMenu textareaRef={textareaRef} items={elements.items} chosenIds={elements.chosenIds} onTextChange={onChange} disabled={disabled} />
    </div>
  )
}

/**
 * The bar's tools under the words, both windows: Elements (their gallery puts one in as `@name`), the Skills the generation follows, a short line, and the words' count.
 */
export function PromptTools({ elements, skills, skillsHint, note, count, max, disabled }: {
  elements: ComposerElements
  skills: DialogSkills
  skillsHint: string
  /** The line beside the tools (what `@name` does, or where the photos go). */
  note: ReactNode
  count: number
  max: number
  disabled?: boolean
}) {
  const intl = useIntl()
  return (
    <div className="flex min-w-0 items-center gap-2" data-testid="prompt-tools">
      <span className="inline-flex shrink-0 items-center gap-2" inert={disabled || undefined}>
        <ElementsControl
          items={elements.items}
          isLoading={elements.isLoading}
          failed={elements.failed}
          onRetry={() => void elements.refresh()}
          chosenIds={elements.chosenIds}
          onToggle={elements.toggle}
          hint={intl.formatMessage({ id: "ai_image.elements_hint", defaultMessage: "Characters, products, places and your brand to use here" })}
        />
        <SkillsControl {...skills.panel} hint={skillsHint} />
      </span>
      <span className="min-w-0 flex-1 text-xs leading-4 text-faint">{note}</span>
      <span className="shrink-0 text-xs tabular-nums text-faint">
        {intl.formatMessage({ id: "ai_image.prompt_count", defaultMessage: "{count} / {max}" }, { count, max })}
      </span>
    </div>
  )
}

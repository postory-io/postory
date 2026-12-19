"use client"

import * as React from "react"
import { useIntl } from "react-intl"

import { cn } from "@/lib/utils"
import { ElementToken } from "@/components/elements/ElementToken"
import { ElementVariablePreview } from "@/components/elements/ElementVariablePreview"
import type { Element } from "@/types/elements"

import { skillTextParts } from "./skillText"

/** A skill's `/slug` in text: the accent colour alone — no pill, border or icon (as in Claude). */
export const SKILL_TEXT = "text-spot-text"

const NO_SLUGS: ReadonlySet<string> = new Set()

/** `text` with each `/slug` of `slugs` and `@slug` of `elementSlugs` or `connectorSlugs` (lowercase) drawn in the accent
 *  colour; the rest as it is. */
export function SkillText({ text, slugs, elementSlugs, connectorSlugs, elementItems }: {
  text: string
  slugs?: ReadonlySet<string> | null
  elementSlugs?: ReadonlySet<string> | null
  connectorSlugs?: ReadonlySet<string> | null
  /** The user's elements: an `@slug` of one opens its preview on hover or a click (a sent message). */
  elementItems?: readonly Element[]
}) {
  if (!slugs?.size && !elementSlugs?.size && !connectorSlugs?.size) return <>{text}</>
  return (
    <>
      {skillTextParts(text, slugs ?? NO_SLUGS, elementSlugs, connectorSlugs).map((part, i) => {
        if (!part.skill) return part.text
        const item = part.text.startsWith("@") && elementSlugs?.has(part.text.slice(1).toLowerCase())
          ? elementItems?.find((one) => one.slug === part.text.slice(1).toLowerCase()) : undefined
        return item
          ? <ElementToken key={i} item={item} text={part.text} className={SKILL_TEXT} />
          : <span key={i} data-testid="skill-text" className={SKILL_TEXT}>{part.text}</span>
      })}
    </>
  )
}

/** The `/slug`s a user message named, as its turn's reply applied them (its `skillsUsed`, the first one after it). */
export function turnSkillSlugs(
  messages: ReadonlyArray<{ type: string; skillsUsed?: Array<{ slug: string }> }>,
  userIndex: number,
): Set<string> | undefined {
  for (let i = userIndex + 1; i < messages.length && messages[i].type !== "user"; i++) {
    const used = messages[i].skillsUsed
    if (used?.length) return new Set(used.map((s) => s.slug.toLowerCase()))
  }
  return undefined
}

type SkillTextareaProps = React.TextareaHTMLAttributes<HTMLTextAreaElement> & {
  value: string
  textareaRef: React.RefObject<HTMLTextAreaElement | null>
  /** The user's skill slugs (lowercase): their `/slug`s show in the accent colour. */
  slugs?: ReadonlySet<string> | null
  /** The user's elements slugs (lowercase): their `@slug`s too. */
  elementSlugs?: ReadonlySet<string> | null
  /** Saved content for composer token previews; omitted on other instruction fields. */
  elementItems?: readonly Element[]
  /** The user's connector slugs (lowercase): their `@slug`s too. */
  connectorSlugs?: ReadonlySet<string> | null
}

/**
 * A textarea whose `/slug`s and `@slug`s (an element's or a connector's) show in the accent colour. A textarea cannot colour part
 * of its text, so with one in it a mirror under it draws the text (same classes: font,
 * size, wrapping) and the textarea's own text goes transparent, its caret kept. The
 * highlight is colour only: any change of weight or spacing would part the two layers.
 */
export function SkillTextarea({ value, textareaRef, slugs, elementSlugs, elementItems, connectorSlugs, className, onScroll, ...rest }: SkillTextareaProps) {
  const intl = useIntl()
  const mirrorRef = React.useRef<HTMLDivElement>(null)
  const mayHold = (!!slugs?.size && value.includes("/"))
    || ((!!elementSlugs?.size || !!connectorSlugs?.size) && value.includes("@"))
  const parts = mayHold ? skillTextParts(value, slugs ?? NO_SLUGS, elementSlugs, connectorSlugs) : null
  const lit = !!parts?.some((part) => part.skill)
  const sync = () => {
    const mirror = mirrorRef.current
    const field = textareaRef.current
    if (!mirror || !field) return
    // A scrolling textarea gives its scrollbar a gutter, so it wraps narrower than the mirror
    // under it: the mirror takes the same gutter, or its lines (and the caret) part from the text.
    const gutter = `${field.offsetWidth - field.clientWidth}px`
    if (mirror.style.paddingRight !== gutter) mirror.style.paddingRight = gutter
    mirror.scrollTop = field.scrollTop
  }
  React.useLayoutEffect(sync)
  // The scrollbar comes and goes as the field grows to its cap, after the render that wrote the text.
  React.useEffect(() => {
    const field = textareaRef.current
    if (!lit || !field || typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(sync)
    observer.observe(field)
    return () => observer.disconnect()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `sync` only reads the two refs
  }, [lit, textareaRef])
  return (
    <ElementVariablePreview items={elementItems} value={value} mirrorRef={mirrorRef} textareaRef={textareaRef}>
      {lit && (
        <div
          ref={mirrorRef}
          aria-hidden={elementItems?.length ? undefined : true}
          data-testid="skill-text-mirror"
          className={cn(className, "pointer-events-none absolute inset-0 overflow-hidden whitespace-pre-wrap break-words")}
        >
          {parts!.map((part, i) => {
            const item = part.skill && part.text.startsWith("@")
              ? elementItems?.find((one) => one.slug === part.text.slice(1).toLowerCase()) : undefined
            return item ? (
              <span
                key={i}
                role="button"
                tabIndex={rest.disabled ? -1 : 0}
                aria-haspopup="dialog"
                aria-label={intl.formatMessage({ id: "elements.preview_named", defaultMessage: "Preview {name}" }, { name: item.name })}
                data-element-preview={item.slug}
                className={cn(SKILL_TEXT, "rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring")}
              >{part.text}</span>
            ) : <span key={i} aria-hidden className={part.skill ? SKILL_TEXT : undefined}>{part.text}</span>
          })}
          {/* A last empty line still takes its height. */}
          {"​"}
        </div>
      )}
      <textarea
        ref={textareaRef}
        value={value}
        onScroll={(e) => {
          sync()
          onScroll?.(e)
        }}
        className={cn(className, "block", lit && "relative text-transparent caret-foreground")}
        {...rest}
      />
    </ElementVariablePreview>
  )
}

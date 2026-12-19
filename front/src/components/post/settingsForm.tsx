"use client"

import { useState, type ReactNode } from "react"
import { cn } from "@/lib/utils"

/**
 * The one look of an account's network settings: every field its label on top,
 * its control under it across the full width, an optional one-line hint under
 * the control (was label left, control right) — and every
 * control one height, one font size, one radius. The Create Post modal and the chat card's strip both draw these.
 */

/** Every control's height (36px) and a row's, so a label, a switch and a field line up. */
export const CONTROL_HEIGHT = "h-9"
export const ROW_HEIGHT = "min-h-9"
/** Every control's box: inputs, select triggers, chip fields, buttons. */
export const CONTROL_BOX = "h-9 rounded-md border border-border bg-card px-2.5 text-[13px] md:text-[13px]"
/** A select trigger at the box's size, as wide as the control column. */
export const SELECT_TRIGGER = cn(CONTROL_BOX, "w-full min-w-0 gap-1.5 shadow-none data-[size=sm]:h-9")
/** A text input at the box's size (over the app's Input, which is taller). */
export const TEXT_INPUT = cn(CONTROL_BOX, "w-full min-w-0 py-0 focus-visible:ring-[3px]")

interface SettingRowProps {
  label: string
  /** The control's id, so a click on the label focuses it. */
  htmlFor?: string
  /** Required with no default: marked the same on every network. */
  required?: boolean
  /** One short line under the control: what it does, or why it is off. */
  hint?: string | null
  children: ReactNode
  "data-field"?: string
}

/** One field: label, control, hint. Rows stack with one gap (`SettingRows`). */
export function SettingRow({ label, htmlFor, required = false, hint, children, "data-field": field }: SettingRowProps) {
  const LabelTag = htmlFor ? "label" : "span"
  return (
    <div data-field={field} className="flex min-w-0 flex-col gap-1.5">
      <LabelTag
        htmlFor={htmlFor}
        className="flex items-center text-[13px] leading-tight text-muted-foreground"
      >
        <span className="min-w-0 break-words">
          {label}
          {required && <span aria-hidden="true" className="ml-0.5 text-destructive">*</span>}
        </span>
      </LabelTag>
      <div className="flex min-w-0 flex-col gap-1">
        <div className={cn(ROW_HEIGHT, "flex min-w-0 items-center")}>{children}</div>
        {hint && <p className="text-xs leading-snug text-muted-foreground">{hint}</p>}
      </div>
    </div>
  )
}

/** The rows of one account's settings, one gap between them. */
export function SettingRows({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("flex flex-col gap-2.5", className)}>{children}</div>
}

/**
 * A text field at the box's size; with `maxLength`, its count at the end.
 * `commit`: what is typed is set on Enter or leaving the field (a pasted link
 * read into an id, a topic trimmed), Escape puts back the saved value.
 */
export function SettingTextInput({
  id, value, onChange, commit, sanitize, maxLength, label, placeholder, type = "text", invalid = false, required = false,
  disabled = false,
}: {
  /** Its row's label points here (`SettingRow`'s `htmlFor`). */
  id?: string
  value: string
  onChange: (value: string | null) => void
  /** Set only on Enter or blur, turned by this first; absent: every keystroke is set. */
  commit?: (draft: string) => string | null
  /** Applied as the user types (characters the network refuses). */
  sanitize?: (raw: string) => string
  maxLength?: number | null
  label: string
  placeholder?: string
  type?: string
  invalid?: boolean
  required?: boolean
  disabled?: boolean
}) {
  // What is typed in a `commit` field until Enter or blur sets it; null: not editing, the value shows.
  const [draft, setDraft] = useState<string | null>(null)
  const shown = draft ?? value
  const done = () => {
    if (!commit || draft === null) return
    const next = commit(draft)
    setDraft(null)
    if ((next ?? "") !== value) onChange(next)
  }
  // A short cap (a title) is worth counting; a link's 2,048 is not.
  const counted = maxLength != null && maxLength <= 500 && type === "text"
  return (
    <div className="relative w-full min-w-0">
      <input
        id={id}
        type={type}
        value={shown}
        disabled={disabled}
        maxLength={maxLength ?? undefined}
        aria-label={label}
        aria-invalid={invalid || undefined}
        aria-required={required || undefined}
        // An edit in progress owns Escape (it puts the saved value back): the modal
        // reads this mark and stays open (Escape in Community opened "Discard post?").
        data-escape-local={commit && draft !== null ? "" : undefined}
        placeholder={placeholder}
        onChange={(event) => {
          const raw = sanitize ? sanitize(event.target.value) : event.target.value
          if (commit) setDraft(raw)
          else onChange(raw || null)
        }}
        onBlur={done}
        onKeyDown={(event) => {
          if (!commit) return
          if (event.key === "Enter") {
            event.preventDefault()
            done()
          } else if (event.key === "Escape" && draft !== null) {
            // The edit is put back and the field stays: its block's own Escape
            // (leave the field) waits for the next one.
            event.preventDefault()
            event.stopPropagation()
            setDraft(null)
          }
        }}
        className={cn(
          TEXT_INPUT,
          "text-foreground outline-none transition-colors placeholder:text-muted-foreground",
          "focus-visible:border-spot-text focus-visible:ring-spot-text/15",
          "aria-invalid:border-destructive aria-invalid:ring-destructive/20",
          "disabled:cursor-not-allowed disabled:bg-muted disabled:opacity-60",
          counted && "pr-14",
        )}
      />
      {counted && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 right-2.5 flex items-center text-xs tabular-nums text-muted-foreground"
        >
          {shown.length}/{maxLength}
        </span>
      )}
    </div>
  )
}

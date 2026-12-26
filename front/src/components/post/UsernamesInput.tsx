"use client"

import { useState } from "react"
import { X } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { CONTROL_BOX } from "@/components/post/settingsForm"

interface UsernamesInputProps {
  value: string[]
  onChange: (value: string[]) => void
  /** The most it holds (the schema's `maxItems`). */
  max: number
  /** What a username must match whole (the schema's item `pattern`); null: any. */
  pattern: string | null
  label: string
  disabled?: boolean
  /** `tags`: free words that may hold spaces (YouTube's tags), shown bare; a space types on. */
  variant?: "usernames" | "tags"
}

/** "@name" is "name", "#tag" is "tag" (the backend strips them too). */
function bare(raw: string, tags: boolean): string {
  return tags ? raw.trim().replace(/^#+/, "").trim() : raw.trim().replace(/^@+/, "")
}

/**
 * A short list of usernames (Instagram's collaborators) or tags as removable
 * chips: Enter, a comma or leaving the field adds what was typed (a space too,
 * for usernames); one that does not match the schema's pattern stays in the
 * field, marked invalid.
 */
export function UsernamesInput({ value, onChange, max, pattern, label, disabled = false, variant = "usernames" }: UsernamesInputProps) {
  const intl = useIntl()
  const tags = variant === "tags"
  const prefix = tags ? "" : "@"
  const [draft, setDraft] = useState("")
  const [invalid, setInvalid] = useState(false)
  const full = value.length >= max
  const matches = (name: string) => !pattern || new RegExp(pattern).test(name)

  const commit = (): boolean => {
    const name = bare(draft, tags)
    if (!name) {
      setDraft("")
      return true
    }
    if (!matches(name)) {
      setInvalid(true)
      return false
    }
    if (!value.some((item) => item.toLowerCase() === name.toLowerCase()) && !full) onChange([...value, name])
    setDraft("")
    setInvalid(false)
    return true
  }

  return (
    <div
      data-testid="usernames-input"
      className={cn(
        // The settings box, growing a line per row of chips.
        CONTROL_BOX,
        "flex h-auto min-h-9 w-full min-w-0 flex-wrap items-center gap-1 py-[5px] focus-within:border-spot-text focus-within:ring-[3px] focus-within:ring-spot-text/15",
        invalid && "border-destructive",
        disabled && "bg-muted opacity-60",
      )}
    >
      {value.map((name) => (
        // A long chip wraps inside itself and grows with its text (a two-line tag spilled out of its box).
        <span key={name} className="inline-flex min-h-6 max-w-full items-center gap-1 rounded-md bg-muted py-0.5 pl-2 pr-1 leading-snug text-foreground">
          <span className="min-w-0 break-words">{prefix}{name}</span>
          <button
            type="button"
            disabled={disabled}
            onClick={() => onChange(value.filter((item) => item !== name))}
            aria-label={tags
              ? intl.formatMessage({ id: "posts.platform_settings.remove_tag", defaultMessage: "Remove {name}" }, { name })
              : intl.formatMessage({ id: "posts.platform_settings.remove_username", defaultMessage: "Remove @{name}" }, { name })}
            className="tap-target inline-flex cursor-pointer rounded-sm text-muted-foreground hover:text-foreground pointer-coarse:p-1.5"
          >
            <X className="size-3" />
          </button>
        </span>
      ))}
      {!full && (
        <input
          value={draft}
          disabled={disabled}
          aria-label={label}
          aria-invalid={invalid || undefined}
          placeholder={tags
            ? intl.formatMessage({ id: "posts.platform_settings.add_tag", defaultMessage: "Add a tag" })
            : intl.formatMessage({ id: "posts.platform_settings.add_username", defaultMessage: "Add @username" })}
          onChange={(event) => {
            setDraft(event.target.value)
            setInvalid(false)
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === "," || (event.key === " " && !tags)) {
              event.preventDefault()
              commit()
            } else if (event.key === "Escape" && draft) {
              // A name half typed is dropped and the field stays; the next Escape leaves it.
              event.stopPropagation()
              setDraft("")
              setInvalid(false)
            } else if (event.key === "Backspace" && !draft && value.length > 0) {
              onChange(value.slice(0, -1))
            }
          }}
          onBlur={() => { commit() }}
          className="h-6 min-w-24 flex-1 bg-transparent outline-none placeholder:text-muted-foreground"
        />
      )}
    </div>
  )
}

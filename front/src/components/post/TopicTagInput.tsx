"use client"

import { useState, useRef, useEffect, useCallback } from "react"
import { X, Check } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { Hint } from "@/components/ui/tooltip"

interface TopicTagInputProps {
  value: string | null
  onChange: (value: string | null) => void
  onBlur?: (value: string | null) => void
  disabled?: boolean
}

const MAX_LENGTH = 50
const INVALID_CHARS = /[.&]/g

export function sanitizeTopic(raw: string): string {
  return raw.replace(INVALID_CHARS, "").slice(0, MAX_LENGTH)
}

export function TopicTagInput({ value, onChange, onBlur, disabled = false }: TopicTagInputProps) {
  const intl = useIntl()
  const placeholder = intl.formatMessage({ id: "posts.card.topic_placeholder", defaultMessage: "Add a topic" })
  const [isEditing, setIsEditing] = useState(false)
  const [draft, setDraft] = useState(value ?? "")
  const inputRef = useRef<HTMLInputElement>(null)

  // Sync draft when value changes externally
  useEffect(() => {
    if (!isEditing) {
      setDraft(value ?? "")
    }
  }, [value, isEditing])

  // Auto-focus input when entering edit mode
  useEffect(() => {
    if (isEditing) {
      inputRef.current?.focus()
    }
  }, [isEditing])

  const commitValue = useCallback(() => {
    const trimmed = draft.trim()
    const newValue = trimmed || null
    onChange(newValue)
    setIsEditing(false)
    onBlur?.(newValue)
  }, [draft, onChange, onBlur])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault()
      commitValue()
    }
    if (e.key === "Escape") {
      e.preventDefault()
      setDraft(value ?? "")
      setIsEditing(false)
    }
  }

  const handleClear = (e: React.MouseEvent) => {
    e.stopPropagation()
    onChange(null)
    setDraft("")
    setIsEditing(false)
    onBlur?.(null)
  }

  // Display mode: show value or "Add a topic" placeholder
  if (!isEditing) {
    if (value) {
      return (
        <div className="flex items-center gap-1 min-w-0">
          <Hint content={value} clipped>
            <button
              type="button"
              onClick={() => !disabled && setIsEditing(true)}
              disabled={disabled}
              className={cn(
                "text-sm font-semibold transition-colors truncate max-w-[80px] sm:max-w-[120px]",
                !disabled && "hover:text-foreground cursor-pointer"
              )}
            >
              {value}
            </button>
          </Hint>
          {!disabled && (
            <button
              type="button"
              onClick={handleClear}
              aria-label={intl.formatMessage({ id: "posts.card.topic_clear", defaultMessage: "Remove topic" })}
              className="inline-flex shrink-0 items-center justify-center p-0.5 text-muted-foreground hover:text-foreground transition-colors"
            >
              <X className="size-3" />
            </button>
          )}
        </div>
      )
    }

    // No value: clickable placeholder
    return (
      <button
        type="button"
        onClick={() => !disabled && setIsEditing(true)}
        disabled={disabled}
        className={cn(
          // truncate (not whitespace-nowrap) so the placeholder can give width back
          // to the account name instead of squeezing it to nothing on phones.
          "text-sm text-muted-foreground transition-colors truncate min-w-0",
          !disabled && "hover:text-muted-foreground cursor-pointer"
        )}
      >
        {placeholder}
      </button>
    )
  }

  // Edit mode: absolute-positioned input that overlays the header row
  return (
    <div className="absolute inset-0 z-10 flex items-center bg-card px-3 gap-2">
      <input
        ref={inputRef}
        type="text"
        value={draft}
        onChange={(e) => setDraft(sanitizeTopic(e.target.value))}
        onBlur={commitValue}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        maxLength={MAX_LENGTH}
        disabled={disabled}
        className="h-full flex-1 min-w-0 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
        onClick={(e) => e.stopPropagation()}
      />
      {/* mousedown keeps focus in the input: a blur would commit the draft before × runs */}
      <button
        type="button"
        onMouseDown={(e) => e.preventDefault()}
        onClick={(e) => {
          e.stopPropagation()
          commitValue()
        }}
        aria-label={intl.formatMessage({ id: "posts.card.topic_save", defaultMessage: "Save topic" })}
        className="shrink-0 text-run-text hover:opacity-80 transition-opacity"
      >
        <Check className="size-4" />
      </button>
      <button
        type="button"
        onMouseDown={(e) => e.preventDefault()}
        onClick={(e) => {
          e.stopPropagation()
          setDraft(value ?? "")
          setIsEditing(false)
        }}
        aria-label={intl.formatMessage({ id: "posts.card.topic_cancel", defaultMessage: "Cancel topic edit" })}
        className="shrink-0 text-muted-foreground hover:text-foreground transition-colors"
      >
        <X className="size-4" />
      </button>
    </div>
  )
}

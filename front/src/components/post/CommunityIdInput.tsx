"use client"

import { useState, useRef, useEffect, useCallback } from "react"
import { X, Check } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { Hint } from "@/components/ui/tooltip"

interface CommunityIdInputProps {
  value: string | null
  onChange: (value: string | null) => void
  onBlur?: (value: string | null) => void
  disabled?: boolean
}

const MAX_LENGTH = 50

/**
 * Extract community ID from a URL or raw ID.
 * Accepts: "1234567890" or "https://x.com/i/communities/1234567890"
 */
export function extractCommunityId(raw: string): string {
  const trimmed = raw.trim()
  const match = trimmed.match(/communities\/(\d+)/)
  if (match) return match[1]
  if (/^\d+$/.test(trimmed)) return trimmed
  return trimmed.slice(0, MAX_LENGTH)
}

export function CommunityIdInput({ value, onChange, onBlur, disabled = false }: CommunityIdInputProps) {
  const intl = useIntl()
  const [isEditing, setIsEditing] = useState(false)
  const [draft, setDraft] = useState(value ?? "")
  const inputRef = useRef<HTMLInputElement>(null)
  const wrapperRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!isEditing) {
      setDraft(value ?? "")
    }
  }, [value, isEditing])

  useEffect(() => {
    if (isEditing) {
      inputRef.current?.focus()
    }
  }, [isEditing])

  const commitValue = useCallback(() => {
    const extracted = extractCommunityId(draft)
    const newValue = extracted || null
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

  if (!isEditing) {
    if (value) {
      return (
        <div className="flex items-center gap-1 min-w-0">
          <Hint content={intl.formatMessage({ id: "posts.card.community_title", defaultMessage: "Community {id}" }, { id: value })}>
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
              aria-label={intl.formatMessage({ id: "posts.card.community_clear", defaultMessage: "Remove community" })}
              className="inline-flex shrink-0 items-center justify-center p-0.5 text-muted-foreground hover:text-foreground transition-colors"
            >
              <X className="size-3" />
            </button>
          )}
        </div>
      )
    }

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
        {intl.formatMessage({ id: "posts.card.community", defaultMessage: "+ Community" })}
      </button>
    )
  }

  // Edit mode: absolute-positioned input that overlays the header row
  return (
    <div ref={wrapperRef} className="absolute inset-0 z-10 flex items-center bg-card px-3 gap-2">
      <input
        ref={inputRef}
        type="text"
        value={draft}
        onChange={(e) => setDraft(e.target.value.slice(0, MAX_LENGTH))}
        onBlur={commitValue}
        onKeyDown={handleKeyDown}
        placeholder={intl.formatMessage({ id: "posts.card.community_placeholder", defaultMessage: "Paste community URL or ID" })}
        maxLength={MAX_LENGTH}
        disabled={disabled}
        className="h-full flex-1 min-w-0 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
        onClick={(e) => e.stopPropagation()}
      />
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation()
          commitValue()
        }}
        className="shrink-0 text-run-text hover:opacity-80 transition-opacity"
      >
        <Check className="size-4" />
      </button>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation()
          setDraft(value ?? "")
          setIsEditing(false)
        }}
        className="shrink-0 text-muted-foreground hover:text-foreground transition-colors"
      >
        <X className="size-4" />
      </button>
    </div>
  )
}

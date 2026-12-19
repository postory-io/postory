"use client"

import { useEffect, useRef, useState } from "react"
import { Plus } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectSeparator, SelectTrigger, SelectValue } from "@/components/ui/select"
import { apiRequest } from "@/services/api"
import { apiErrorMessage } from "@/lib/apiErrorText"
import { CONTROL_HEIGHT, SELECT_TRIGGER, TEXT_INPUT } from "@/components/post/settingsForm"
import { cn } from "@/lib/utils"

export interface AccountChoice {
  value: string
  label: string
  detail?: string | null
}

interface AccountChoices {
  options: AccountChoice[]
  can_create: boolean
}

const NEW = "__new__"
// One list per account and path for the page's life: the summary and the picker share it.
const cache = new Map<string, Promise<AccountChoices>>()

export function choicesPath(template: string, connectionId: string): string {
  return template.replace("{connection_id}", encodeURIComponent(connectionId))
}

export function loadChoices(path: string, fresh = false): Promise<AccountChoices> {
  if (fresh || !cache.has(path)) {
    const request = apiRequest<AccountChoices>(path)
    request.catch(() => cache.delete(path))
    cache.set(path, request)
  }
  return cache.get(path)!
}

/** The label of a picked choice once its list has loaded (the panel's summary). */
export function useChoiceLabel(path: string | null, value: unknown): string | null {
  const [label, setLabel] = useState<string | null>(null)
  useEffect(() => {
    if (!path || typeof value !== "string" || !value) return
    let live = true
    loadChoices(path).then(
      (choices) => live && setLabel(choices.options.find((option) => option.value === value)?.label ?? null),
      () => undefined,
    )
    return () => { live = false }
  }, [path, value])
  return typeof value === "string" && value ? label : null
}

interface AccountChoiceSelectProps {
  /** The list's path for this account (`x-postory-options`, its `{connection_id}` filled). */
  path: string
  label: string
  value: string | null
  required: boolean
  disabled?: boolean
  onChange: (value: string | null) => void
}

/**
 * A setting whose choices live on the user's account (a Pinterest board): its
 * list read from the server, and a new one made in place when the server allows.
 */
export function AccountChoiceSelect({ path, label, value, required, disabled, onChange }: AccountChoiceSelectProps) {
  const intl = useIntl()
  const [choices, setChoices] = useState<AccountChoices | null>(null)
  // The path whose list failed to load and the server's reason (a dead sign-in
  // says "Reconnect Pinterest"): a new account's path starts clean.
  const [failure, setFailure] = useState<{ path: string; error: unknown } | null>(null)
  const failed = failure?.path === path
  const failureReason = failed && apiErrorMessage(failure.error, "", intl)
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState("")
  const [saving, setSaving] = useState(false)
  // The new-board form gives focus back to the Board select when it closes
  // (Escape, Cancel, a board made): focus left on the page would let the next
  // Escape offer to discard the whole post.
  const triggerRef = useRef<HTMLButtonElement>(null)
  const refocusRef = useRef(false)
  const closeForm = () => {
    refocusRef.current = true
    setCreating(false)
  }
  useEffect(() => {
    if (creating || !refocusRef.current) return
    refocusRef.current = false
    triggerRef.current?.focus()
  }, [creating])

  useEffect(() => {
    let live = true
    loadChoices(path).then(
      (next) => live && setChoices(next),
      (err) => live && setFailure({ path, error: err }),
    )
    return () => { live = false }
  }, [path])

  const create = async () => {
    const text = name.trim()
    if (!text) return
    setSaving(true)
    try {
      const made = await apiRequest<AccountChoice>(path, { method: "POST", body: { label: text } })
      // The network's list may not show a board made a moment ago: keep it in.
      const fresh = await loadChoices(path, true).catch(() => choices ?? { options: [], can_create: true })
      const next = fresh.options.some((option) => option.value === made.value)
        ? fresh
        : { ...fresh, options: [made, ...fresh.options] }
      cache.set(path, Promise.resolve(next))
      setChoices(next)
      onChange(made.value)
      closeForm()
      setName("")
    } catch {
      toast.error(intl.formatMessage({ id: "posts.platform_settings.create_choice_failed", defaultMessage: "The board was not created. Try again." }))
    } finally {
      setSaving(false)
    }
  }

  if (creating) {
    return (
      <form
        className="flex w-full min-w-0 items-center gap-1.5"
        // Escape closes this form, never the composer it sits in.
        data-escape-local=""
        onKeyDown={(event) => {
          if (event.key !== "Escape") return
          event.stopPropagation()
          closeForm()
        }}
        onSubmit={(event) => { event.preventDefault(); void create() }}
      >
        <input
          autoFocus
          value={name}
          maxLength={50}
          aria-label={intl.formatMessage({ id: "posts.platform_settings.new_choice_name", defaultMessage: "New board name" })}
          onChange={(event) => setName(event.target.value)}
          className={cn(TEXT_INPUT, "flex-1 outline-none focus-visible:border-spot-text focus-visible:ring-spot-text/15")}
        />
        <Button type="submit" size="sm" className={cn(CONTROL_HEIGHT, "rounded-md")} disabled={saving || !name.trim()}>
          {intl.formatMessage({ id: "posts.platform_settings.create_choice", defaultMessage: "Create" })}
        </Button>
        <Button type="button" size="sm" variant="ghost" className={cn(CONTROL_HEIGHT, "rounded-md")} onClick={closeForm}>
          {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
        </Button>
      </form>
    )
  }

  const options = choices?.options ?? []
  // A board picked before the list loaded, or one since removed, still shows its id.
  const known = !value || options.some((option) => option.value === value)
  return (
    <div className="flex w-full min-w-0 flex-col gap-1">
      <Select
        value={value ?? undefined}
        disabled={disabled || (!choices && !failed)}
        onValueChange={(next) => (next === NEW ? setCreating(true) : onChange(next))}
      >
        <SelectTrigger
          ref={triggerRef}
          size="sm"
          aria-label={label}
          aria-invalid={(required && !value) || undefined}
          className={SELECT_TRIGGER}
        >
          <SelectValue placeholder={failed
            ? intl.formatMessage({ id: "posts.platform_settings.choices_failed", defaultMessage: "Couldn't load" })
            : choices
              ? intl.formatMessage({ id: "posts.platform_settings.choose", defaultMessage: "Choose…" })
              : intl.formatMessage({ id: "posts.platform_settings.choices_loading", defaultMessage: "Loading…" })}
          />
        </SelectTrigger>
        <SelectContent>
          {!known && value && <SelectItem value={value} className="text-[13px]">{value}</SelectItem>}
          {options.map((option) => (
            <SelectItem key={option.value} value={option.value} className="text-[13px]">
              {option.label}
              {option.detail && <span className="text-muted-foreground"> · {option.detail}</span>}
            </SelectItem>
          ))}
          {choices?.can_create && (
            <>
              {options.length > 0 && <SelectSeparator />}
              <SelectItem value={NEW} className="text-[13px]">
                <Plus className="size-3.5" />
                {intl.formatMessage({ id: "posts.platform_settings.new_choice", defaultMessage: "New board" })}
              </SelectItem>
            </>
          )}
        </SelectContent>
      </Select>
      {failureReason && (
        <p role="alert" data-testid="account-choices-error" className="text-destructive text-xs">{failureReason}</p>
      )}
    </div>
  )
}

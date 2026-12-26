"use client"

import { useState, type ReactNode } from "react"
import { ChevronDown } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Hint } from "@/components/ui/tooltip"
import { ChannelChecklist } from "@/components/post/ChannelChecklist"
import { MAX_DRAFT_ACCOUNTS, channelConnectors } from "@/components/post/composerChannels"
import { cn } from "@/lib/utils"
import type { ConnectorResponse } from "@/types/connector"

const sameSet = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && a.every((id) => b.includes(id))

/**
 * The chat card's accounts: a checkbox list, All / None on top,
 * that stays open while the user ticks — one save when it closes (`onChange`,
 * the card's `targetConnectionIds`), its rows the `ChannelChecklist`. An account already queued, publishing or
 * published (`locked`, why) stays ticked; another may be added beside it. Up to
 * a draft's 10 accounts (`MAX_DRAFT_ACCOUNTS`). The trigger: one account's name as
 * the card's header always showed it (`single`), several "3 channels ▾", none
 * "No channel ▾".
 */
export function SessionAccountPicker({
  connectors,
  selectedIds,
  locked = {},
  single,
  disabled = false,
  disabledReason,
  onChange,
}: {
  connectors: readonly ConnectorResponse[]
  /** The card's accounts now, its main one first. */
  selectedIds: readonly string[]
  /** Accounts that cannot be unticked, by why (their delivery is queued or out). */
  locked?: Record<string, string>
  /** The trigger's words with one account ticked: its name and badge. */
  single: ReactNode
  disabled?: boolean
  disabledReason?: string | null
  /** The new list, once the picker closes with a change. */
  onChange: (ids: string[]) => Promise<unknown> | void
}) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<string[] | null>(null)
  // The list the user left while its save runs: the trigger shows it, never the old one.
  const [saving, setSaving] = useState<string[] | null>(null)
  const shownIds = draft ?? saving ?? selectedIds
  const selected = new Set(shownIds)
  const rows = channelConnectors(connectors, selected)
  const lockedIds = Object.keys(locked)

  const max = MAX_DRAFT_ACCOUNTS
  const capReached = () => toast.error(intl.formatMessage(
    { id: "composer.channels.max_reached", defaultMessage: "A post can go to up to {max} channels" },
    { max },
  ))
  const toggle = (id: string) => {
    if (locked[id]) return
    const current = draft ?? [...selectedIds]
    if (current.includes(id)) {
      setDraft(current.filter((x) => x !== id))
      return
    }
    if (current.length >= max) {
      capReached()
      return
    }
    setDraft([...current, id])
  }
  const selectAll = () => {
    const current = draft ?? [...selectedIds]
    const room = max - current.length
    const missing = rows.map((c) => c.id).filter((id) => !current.includes(id))
    if (missing.length > room) capReached()
    setDraft([...current, ...missing.slice(0, Math.max(0, room))])
  }
  // None keeps what cannot be unticked.
  const selectNone = () => setDraft((draft ?? [...selectedIds]).filter((id) => lockedIds.includes(id)))

  const onOpenChange = (next: boolean) => {
    setOpen(next)
    if (next) {
      setDraft([...selectedIds])
      return
    }
    const picked = draft
    setDraft(null)
    if (!picked || sameSet(picked, selectedIds)) return
    setSaving(picked)
    void Promise.resolve(onChange(picked)).finally(() => setSaving(null))
  }

  const count = shownIds.length
  const label = count === 1
    ? single
    : (
      <>
        <span className="truncate">
          {count === 0
            ? intl.formatMessage({ id: "posts.card.no_account", defaultMessage: "No channel" })
            : intl.formatMessage(
              { id: "composer.account.count_badge", defaultMessage: "{count, plural, one {# channel} other {# channels}}" },
              { count },
            )}
        </span>
        <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
      </>
    )

  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <Hint content={disabled ? disabledReason : null}>
        <PopoverTrigger asChild>
          <button
            type="button"
            data-testid="session-account-picker"
            data-count={count}
            disabled={disabled}
            onClick={(e) => e.stopPropagation()}
            className={cn(
              "tap-target inline-flex min-w-0 cursor-pointer items-center gap-0.5 border-none bg-transparent p-0 text-left text-sm font-semibold text-foreground hover:underline disabled:cursor-not-allowed disabled:no-underline",
              count === 0 && "text-muted-foreground",
            )}
          >
            {label}
          </button>
        </PopoverTrigger>
      </Hint>
      <PopoverContent
        align="start"
        className="w-72 p-0"
        data-testid="session-account-picker-list"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-1 border-b border-border px-2 py-1">
          <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={selectAll} data-testid="session-account-picker-all">
            {intl.formatMessage({ id: "posts.card.accounts_all", defaultMessage: "All" })}
          </Button>
          <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={selectNone} data-testid="session-account-picker-none">
            {intl.formatMessage({ id: "posts.card.accounts_none", defaultMessage: "None" })}
          </Button>
        </div>
        <ChannelChecklist
          className="max-h-64"
          onToggle={toggle}
          rowTestId={(id) => `session-account-option-${id}`}
          rows={rows.map((connector) => {
            const why = locked[connector.id]
            return {
              account: connector,
              checked: selected.has(connector.id),
              disabled: !!why,
              note: why ? { text: why, tone: "muted" as const } : undefined,
            }
          })}
        />
      </PopoverContent>
    </Popover>
  )
}

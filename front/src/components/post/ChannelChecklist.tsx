"use client"

import type { ReactNode } from "react"
import { Check, TriangleAlert } from "lucide-react"

import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { accountLabel } from "@/lib/platformNames"
import { cn } from "@/lib/utils"

export interface ChecklistAccount {
  id: string
  platform: string
  platform_avatar_url?: string | null
  platform_username?: string | null
  platform_display_name?: string | null
}

export interface ChannelChecklistRow {
  account: ChecklistAccount
  checked: boolean
  /** Cannot be ticked or unticked now (the cap, over the plan, a delivery queued). */
  disabled?: boolean
  /** One line under the name: why it is shut, or what it needs. */
  note?: { text: string; testId?: string; tone?: "wait" | "muted" }
  /** The amber mark on its avatar: it needs reconnecting. */
  reconnect?: boolean
  /** At the row's end ("Main"). */
  tag?: ReactNode
  /** A control beside the row, never inside its button (Reconnect). */
  action?: ReactNode
}

/**
 * The one list of channels to tick: the chat composer's "Write for",
 * a chat card's accounts and the composer's "+N" all show their accounts as these rows —
 * a check, the avatar, the name and handle, one note, an end tag. Each caller keeps its
 * own trigger, cap and save.
 */
export function ChannelChecklist({ rows, onToggle, rowTestId, className, empty }: {
  rows: readonly ChannelChecklistRow[]
  onToggle: (id: string) => void
  /** A row's test id from its account's. */
  rowTestId?: (id: string) => string
  /** The scroll box: its height. */
  className?: string
  /** Shown when there are no rows. */
  empty?: ReactNode
}) {
  return (
    <ul className={cn("overflow-y-auto overflow-x-hidden py-1", className)}>
      {rows.map(({ account, checked, disabled, note, reconnect, tag, action }) => {
        const handle = accountLabel(account)
        const name = account.platform_display_name || handle
        return (
          <li key={account.id} className="relative" data-testid={rowTestId?.(account.id)}>
            <button
              type="button"
              role="checkbox"
              aria-checked={checked}
              disabled={disabled}
              onClick={() => onToggle(account.id)}
              className="flex w-full cursor-pointer items-center gap-2.5 px-3 py-2 text-left transition-colors hover:bg-glass-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span
                aria-hidden
                className={cn(
                  "flex size-4 shrink-0 items-center justify-center border",
                  checked ? "border-spot-text bg-spot-text text-background" : "border-line2",
                )}
              >
                {checked && <Check className="size-3" strokeWidth={3} />}
              </span>
              <span className="relative inline-flex shrink-0">
                <PlatformAvatar
                  platform={account.platform}
                  avatarUrl={account.platform_avatar_url}
                  username={account.platform_username}
                  displayName={account.platform_display_name}
                  size={24}
                />
                {reconnect && <ReconnectDot />}
              </span>
              <span className="min-w-0 flex-1">
                <span className="ltr-run block truncate text-sm text-ink">{name}</span>
                {handle && handle !== name && <span className="ltr-run block truncate text-xs text-faint">{handle}</span>}
                {note && (
                  <span
                    data-testid={note.testId}
                    className={cn(
                      "block truncate text-xs",
                      note.tone === "muted" ? "text-faint" : "text-wait-text",
                      action && "pr-16",
                    )}
                  >
                    {note.text}
                  </span>
                )}
              </span>
              {tag && <span className="shrink-0 text-[11px] text-spot-text">{tag}</span>}
            </button>
            {action && <span className="absolute bottom-2 right-3">{action}</span>}
          </li>
        )
      })}
      {rows.length === 0 && empty}
    </ul>
  )
}

/** The quiet mark of an account that needs reconnecting: an amber warning on its avatar's top-right. */
export function ReconnectDot() {
  return (
    <span
      aria-hidden
      data-testid="account-reconnect-badge"
      className="absolute -right-1 -top-1 flex size-3 items-center justify-center rounded-full bg-wait text-background ring-2 ring-background"
    >
      <TriangleAlert className="size-2" strokeWidth={3} />
    </span>
  )
}

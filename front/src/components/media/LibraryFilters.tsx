"use client"

import { useEffect, useState, type ReactNode } from "react"
import { ArrowDownUp, Check, ListFilter, X } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { atHandle } from "@/lib/platformNames"
import { cn } from "@/lib/utils"
import { CONNECTORS_CHANGED_EVENT, listConnectors } from "@/services/connectors"
import type { MediaFilters, MediaSort, MediaSource, MediaUsedIn } from "@/services/mediaLibrary"
import type { ConnectorResponse } from "@/types/connector"
import type { MediaKind } from "@/types/post"

import { SORTS, type LibraryView } from "./useLibraryView"

const USED_IN: MediaUsedIn[] = ["draft", "scheduled", "published", "unused"]
const SOURCES: MediaSource[] = ["upload", "post", "ai", "chat", "connector", "api"]

/** The user's connected accounts, for the Account filter; read once the gallery opens (null until then). */
export function useLibraryAccounts(active: boolean): ConnectorResponse[] | null {
  const [accounts, setAccounts] = useState<ConnectorResponse[] | null>(null)
  useEffect(() => {
    if (!active) return
    let current = true
    const read = () => listConnectors()
      .then((list) => { if (current) setAccounts(list.connectors) })
      .catch((err: unknown) => console.error("Accounts for the media filter failed to load", err))
    void read()
    window.addEventListener(CONNECTORS_CHANGED_EVENT, read)
    return () => {
      current = false
      window.removeEventListener(CONNECTORS_CHANGED_EVENT, read)
    }
  }, [active])
  return accounts
}

function typeLabel(intl: IntlShape, type: MediaKind) {
  return intl.formatMessage({ id: "media_library.filter_type_value", defaultMessage: "{type, select, image {Images} audio {Audio} other {Videos}}" }, { type })
}

function usedInLabel(intl: IntlShape, value: MediaUsedIn) {
  return intl.formatMessage(
    { id: "media_library.filter_used_in_value", defaultMessage: "{value, select, draft {Drafts} scheduled {Scheduled} published {Published} other {Not in any post}}" },
    { value },
  )
}

export function sourceLabel(intl: IntlShape, value: MediaSource) {
  return intl.formatMessage(
    { id: "media_library.filter_source_value", defaultMessage: "{value, select, upload {Uploaded} ai {AI-generated} chat {From chat} post {From posts} connector {From connectors} other {From API and apps}}" },
    { value },
  )
}

export function sortLabel(intl: IntlShape, sort: MediaSort) {
  return intl.formatMessage(
    { id: "media_library.sort_value", defaultMessage: "{sort, select, oldest {Oldest} recently_used {Recently used} largest {Largest} name {Name} other {Newest}}" },
    { sort },
  )
}

function toggle<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value]
}

function Choice({ on, onClick, children, testId }: { on: boolean; onClick: () => void; children: ReactNode; testId?: string }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick} data-testid={testId}
      className={cn(
        "inline-flex h-8 max-w-full min-w-0 items-center gap-1.5 rounded-full border px-3 text-[13px] pointer-coarse:h-10 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring",
        on ? "border-spot-text bg-spot/15 font-medium text-foreground" : "border-line2 bg-card text-foreground hover:bg-muted",
      )}>
      {on && <Check className="size-3.5 shrink-0 text-spot-text" aria-hidden />}
      {children}
    </button>
  )
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={title} className="space-y-2">
      <p className="text-xs font-medium text-dim">{title}</p>
      <div className="flex flex-wrap gap-1.5">{children}</div>
    </div>
  )
}

function accountName(account: ConnectorResponse) {
  return account.platform_username ? atHandle(account.platform_username) : (account.platform_display_name ?? account.platform)
}

/** The Filters button: Type, Used in, Account, Source — every choice combines. */
export function LibraryFiltersButton({ view, accounts, compact }: { view: LibraryView; accounts: ConnectorResponse[]; compact?: boolean }) {
  const intl = useIntl()
  const { filters, setFilters } = view
  const set = (patch: Partial<MediaFilters>) => setFilters({ ...filters, ...patch })
  const label = intl.formatMessage({ id: "media_library.filters", defaultMessage: "Filters" })
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" size={compact ? "sm" : "default"} className="rounded-[11px] bg-transparent shadow-none max-sm:has-[>svg]:px-3" data-testid="library-filters-button"
          aria-label={view.activeCount ? intl.formatMessage({ id: "media_library.filters_on", defaultMessage: "Filters, {count} on" }, { count: view.activeCount }) : label}>
          <ListFilter className="size-4" aria-hidden />
          <span className="max-sm:sr-only">{label}</span>
          {view.activeCount > 0 && <span aria-hidden
            className="min-w-5 rounded-full bg-spot px-1.5 text-center text-[11px] leading-5 font-semibold text-spot-ink tabular-nums">
            {intl.formatNumber(view.activeCount)}
          </span>}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" collisionPadding={24} className="max-h-[var(--radix-popover-content-available-height)] w-[min(22rem,calc(100vw-3rem))] space-y-4 overflow-y-auto overscroll-contain p-4" data-testid="library-filters">
        <Group title={intl.formatMessage({ id: "media_library.filter_type", defaultMessage: "Type" })}>
          {(["image", "video", "audio"] as const).map((type) => (
            <Choice key={type} on={filters.type === type} onClick={() => set({ type: filters.type === type ? null : type })}>
              {typeLabel(intl, type)}
            </Choice>
          ))}
        </Group>
        <Group title={intl.formatMessage({ id: "media_library.filter_used_in", defaultMessage: "Used in" })}>
          {USED_IN.map((value) => (
            <Choice key={value} on={filters.usedIn.includes(value)} onClick={() => set({ usedIn: toggle(filters.usedIn, value) })}>
              {usedInLabel(intl, value)}
            </Choice>
          ))}
        </Group>
        {accounts.length > 0 && <Group title={intl.formatMessage({ id: "media_library.filter_account", defaultMessage: "Account" })}>
          {accounts.map((account) => (
            <Choice key={account.id} on={filters.accountIds.includes(account.id)}
              onClick={() => set({ accountIds: toggle(filters.accountIds, account.id) })}>
              <PlatformAvatar platform={account.platform} avatarUrl={account.platform_avatar_url} username={account.platform_username}
                displayName={account.platform_display_name} size={20} wrapperClassName="-ml-1.5 shrink-0" />
              <span className="truncate">{accountName(account)}</span>
            </Choice>
          ))}
        </Group>}
        <Group title={intl.formatMessage({ id: "media_library.filter_source", defaultMessage: "Source" })}>
          {SOURCES.map((value) => (
            <Choice key={value} on={filters.sources.includes(value)}
              onClick={() => set({ sources: toggle(filters.sources, value) })}>
              {sourceLabel(intl, value)}
            </Choice>
          ))}
        </Group>
        {view.filtered && <div className="flex justify-end border-t border-line2 pt-3">
          <Button variant="ghost" size="sm" onClick={view.clearFilters}>
            {intl.formatMessage({ id: "media_library.clear_filters", defaultMessage: "Clear all" })}
          </Button>
        </div>}
      </PopoverContent>
    </Popover>
  )
}

/** The sort menu: Newest (a folder's own order), Oldest, Recently used, Largest, Name. */
export function LibrarySortMenu({ view, compact }: { view: LibraryView; compact?: boolean }) {
  const intl = useIntl()
  const label = intl.formatMessage({ id: "media_library.sort", defaultMessage: "Sort" })
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size={compact ? "sm" : "default"} className="rounded-[11px] bg-transparent shadow-none max-sm:has-[>svg]:px-3" data-testid="library-sort-button"
          aria-label={`${label}: ${sortLabel(intl, view.sort)}`}>
          <ArrowDownUp className="size-4" aria-hidden />
          <span className="max-sm:sr-only">{sortLabel(intl, view.sort)}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-44">
        <DropdownMenuLabel className="text-xs text-dim">{label}</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={view.sort} onValueChange={(next) => view.setSort(next as MediaSort)}>
          {SORTS.map((sort) => <DropdownMenuRadioItem key={sort} value={sort}>{sortLabel(intl, sort)}</DropdownMenuRadioItem>)}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** The filters on, each removable, and Clear all. Nothing while none is on. In the inverse colours, so a filter left on is
 * seen ("…"). */
export function LibraryActiveFilters({ view, accounts }: { view: LibraryView; accounts: ConnectorResponse[] }) {
  const intl = useIntl()
  const { filters, setFilters } = view
  if (!view.filtered) return null
  const chips: { key: string; label: ReactNode; text: string; remove: () => void }[] = []
  if (filters.type) {
    const text = typeLabel(intl, filters.type)
    chips.push({ key: "type", label: text, text, remove: () => setFilters({ ...filters, type: null }) })
  }
  for (const value of filters.usedIn) {
    const text = usedInLabel(intl, value)
    chips.push({ key: `used-${value}`, label: text, text, remove: () => setFilters({ ...filters, usedIn: filters.usedIn.filter((v) => v !== value) }) })
  }
  for (const id of filters.accountIds) {
    const account = accounts.find((a) => a.id === id)
    if (!account) continue
    const text = accountName(account)
    chips.push({
      key: `account-${id}`, text,
      label: <>
        <PlatformAvatar platform={account.platform} avatarUrl={account.platform_avatar_url} username={account.platform_username}
          displayName={account.platform_display_name} size={18} wrapperClassName="-ml-1 shrink-0" />
        <span className="truncate">{text}</span>
      </>,
      remove: () => setFilters({ ...filters, accountIds: filters.accountIds.filter((v) => v !== id) }),
    })
  }
  for (const value of filters.sources) {
    const text = sourceLabel(intl, value)
    chips.push({ key: `source-${value}`, label: text, text, remove: () => setFilters({ ...filters, sources: filters.sources.filter((v) => v !== value) }) })
  }
  return (
    <div className="flex flex-wrap items-center gap-1.5" data-testid="library-active-filters">
      {chips.map((chip) => (
        <span key={chip.key} className="inline-flex h-7 max-w-full min-w-0 items-center gap-1.5 rounded-full bg-foreground pr-1 pl-2.5 text-xs font-medium text-background pointer-coarse:h-9">
          {chip.label}
          <button type="button" onClick={chip.remove}
            className="tap-target flex size-5 shrink-0 items-center justify-center rounded-full text-background/70 pointer-coarse:size-8 outline-none hover:bg-background/15 hover:text-background focus-visible:ring-2 focus-visible:ring-ring"
            aria-label={intl.formatMessage({ id: "media_library.remove_filter", defaultMessage: "Remove filter {name}" }, { name: chip.text })}>
            <X className="size-3" aria-hidden />
          </button>
        </span>
      ))}
      <Button variant="ghost" size="xs" className="text-dim" onClick={view.clearFilters} data-testid="library-clear-filters">
        {intl.formatMessage({ id: "media_library.clear_filters", defaultMessage: "Clear all" })}
      </Button>
    </div>
  )
}

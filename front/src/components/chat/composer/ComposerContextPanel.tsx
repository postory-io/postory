"use client"

import { useRef, useState } from "react"
import { useIntl, type IntlShape } from "react-intl"
import { Loader2, Pencil, Plug, Plus, RotateCw, Settings2 } from "lucide-react"
import Link from "next/link"

import { TOOL_ICON } from "@/components/chat/composer/glass"
import { MultiSegmentGroup, SettingsPanel, SettingsSection } from "@/components/chat/composer/settings"
import { SearchField } from "@/components/chat/composer/settings/SearchField"
import { ToolConnectorLogo } from "@/components/toolConnectors/ToolConnectorLogo"
import { TOOL_CONNECTORS_PATH } from "@/components/toolConnectors/toolConnectorText"
import { Hint } from "@/components/ui/tooltip"
import { useRoomySide } from "@/hooks/useRoomySide"
import { cn } from "@/lib/utils"
import type { ToolConnection } from "@/services/toolConnectors"

/**
 * The Connectors popover: a row puts the connector's `@slug` in the message or
 * takes it out; the ones the message names are its choice. Every ready connector is in every chat
 * anyway — `@` only points the agent at one.
 */
export interface ToolConnectorsPanelProps {
  /** The agent can use connectors in this chat (Home chats, and a card's chat after its first turn); else the panel says it cannot. */
  available: boolean
  /** The connectors the agent can use now: on in Settings and connected. */
  connections: ToolConnection[]
  isLoading: boolean
  /** The load failed: nothing to show, not an empty list. */
  failed?: boolean
  onRetry?: () => void
  /** Some of the user's connectors are off, need a reconnect or a review: Settings has them. */
  needsSettings: boolean
  chosenIds: string[]
  onToggle: (id: string) => void
}

const LINK = "tap-target inline-flex cursor-pointer items-center gap-1.5 text-[13px] text-dim hover:text-ink"

/** One width (approved plan 12-02: one popup of ~400 px, no columns). */
const PANEL_WIDTH = "w-[min(calc(100vw-16px),400px)]"

/** The panel stays this short: the list scrolls in its own place, its search and link in view. */
const PANEL_HEIGHT = "max-h-[min(var(--radix-popover-content-available-height),30rem)] overflow-y-hidden"

/**
 * The composer's Connectors button (Elements have their own gallery, `ElementsControl`):
 * a plug beside the other settings opens a search over the user's ready connectors; a click puts
 * one in or takes it out of this message. One in use puts a dot on the plug.
 * A popover from md, a bottom sheet below (the composer settings panel).
 */
export function ComposerContextPanel({ toolConnectors }: { toolConnectors?: ToolConnectorsPanelProps }) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const { ref: triggerRef, side: panelSide, measure: measureSide } = useRoomySide()
  if (!toolConnectors) return null

  const title = intl.formatMessage({ id: "tool_connectors.title", defaultMessage: "Connectors" })
  const count = toolConnectors.available ? toolConnectors.chosenIds.length : 0
  // What is on, said: the icon shows only a dot.
  const label = count > 0
    ? intl.formatMessage({ id: "chat.toolbar.connectors_chosen", defaultMessage: "Connectors: {count} on" }, { count })
    : title

  return (
    <SettingsPanel
      title={title}
      tooltip={label}
      open={open}
      onOpenChange={(next) => {
        if (next) measureSide()
        setOpen(next)
      }}
      align="end"
      side={panelSide}
      className={cn(PANEL_WIDTH, PANEL_HEIGHT)}
      data-testid="context-panel"
      trigger={
        <button
          ref={triggerRef}
          type="button"
          aria-label={label}
          data-testid="context-selector"
          data-chosen={count > 0 ? "" : undefined}
          className={TOOL_ICON}
        >
          <span className="relative inline-flex">
            <Plug className="size-[18px]" aria-hidden />
            {count > 0 && <span className="absolute -right-0.5 -top-0.5 size-1.5 rounded-full bg-ink" aria-hidden />}
          </span>
        </button>
      }
    >
      <div className="flex min-h-0 flex-col justify-between gap-3">
        <SettingsSection label={intl.formatMessage({ id: "chat.toolbar.your_connectors", defaultMessage: "Your connectors" })} className="min-h-0">
          {toolConnectors.available ? <ConnectorOptions panel={toolConnectors} /> : (
            <EmptyNote text={intl.formatMessage({ id: "chat.toolbar.connectors_unavailable", defaultMessage: "Connectors aren’t available in this chat." })} />
          )}
        </SettingsSection>
        <div className="flex shrink-0 flex-wrap items-center gap-x-5 gap-y-2">
          <Link href={TOOL_CONNECTORS_PATH} className={LINK}>
            <Settings2 className="size-3.5" aria-hidden />
            {intl.formatMessage({ id: "chat.toolbar.manage_connectors", defaultMessage: "Manage connectors" })}
          </Link>
        </div>
      </div>
    </SettingsPanel>
  )
}

/** A list: scrolls in its own place, its search and link staying in view. */
const LIST = "min-h-0 overflow-y-auto overscroll-contain rounded-md"

/**
 * A list with its search field over it. While a search holds words the list keeps the height it had: the panel
 * opens upward, so a shrinking list would move the field. Escape in the field clears it first (SearchField).
 */
function SearchedList({ placeholder, testId, query, onQueryChange, children }: {
  placeholder: string
  testId: string
  query: string
  onQueryChange: (query: string) => void
  children: React.ReactNode
}) {
  const listRef = useRef<HTMLDivElement>(null)
  const [listHeight, setListHeight] = useState<number | null>(null)
  const change = (next: string) => {
    if (!query && next) setListHeight(listRef.current?.offsetHeight ?? null)
    if (!next) setListHeight(null)
    onQueryChange(next)
  }
  return (
    <>
      <SearchField value={query} onChange={change} label={placeholder} data-testid={testId} />
      <div ref={listRef} className={LIST} style={query && listHeight ? { minHeight: listHeight } : undefined}>{children}</div>
    </>
  )
}

/** What a connector's row says under its name: how many of its tools are on. */
function connectorHint(connection: ToolConnection, intl: IntlShape): string {
  return intl.formatMessage(
    { id: "chat.toolbar.connector_tools", defaultMessage: "{count, plural, one {# tool} other {# tools}}" },
    { count: connection.tools.filter((tool) => tool.policy !== "off").length },
  )
}

/** The user's ready connectors: a click puts `@slug` in the message or takes it out. */
function ConnectorOptions({ panel }: { panel: ToolConnectorsPanelProps }) {
  const intl = useIntl()
  const [query, setQuery] = useState("")
  const { connections } = panel
  if (connections.length === 0) {
    if (panel.isLoading) return <Loading />
    if (panel.failed) {
      return (
        <EmptyNote text={intl.formatMessage({ id: "tool_connectors.connections_failed", defaultMessage: "Couldn’t load your connectors" })}>
          {panel.onRetry && (
            <button type="button" className={cn(LINK, "text-ink hover:underline")} onClick={panel.onRetry} data-testid="connectors-retry">
              <RotateCw className="size-3.5" aria-hidden />
              {intl.formatMessage({ id: "tool_connectors.retry", defaultMessage: "Retry" })}
            </button>
          )}
        </EmptyNote>
      )
    }
    // The footer's Manage connectors opens them.
    if (panel.needsSettings) {
      return <EmptyNote text={intl.formatMessage({ id: "chat.toolbar.connectors_need_settings", defaultMessage: "Your connectors need a look in Settings first." })} />
    }
    return (
      <EmptyNote text={intl.formatMessage({ id: "chat.toolbar.no_connectors", defaultMessage: "Let the agent read your Notion, Canva and other tools." })}>
        <Link href={TOOL_CONNECTORS_PATH} className={cn(LINK, "text-ink hover:underline")} data-testid="connectors-connect-first">
          <Plus className="size-3.5" aria-hidden />
          {intl.formatMessage({ id: "chat.toolbar.connect_first", defaultMessage: "Connect your first tool" })}
        </Link>
      </EmptyNote>
    )
  }
  const q = query.trim().toLowerCase()
  const found = q ? connections.filter((c) => c.name.toLowerCase().includes(q) || c.chat_slug.toLowerCase().includes(q)) : connections
  return (
    <SearchedList placeholder={intl.formatMessage({ id: "tool_connectors.search", defaultMessage: "Search connectors" })} testId="connectors-search" query={query} onQueryChange={setQuery}>
      {found.length === 0 ? (
        <p role="status" data-testid="connectors-search-empty" className="rounded-md bg-seg-track px-3 py-3 text-center text-xs text-dim">
          {intl.formatMessage({ id: "elements.no_match", defaultMessage: "Nothing matches “{query}”" }, { query: query.trim() })}
        </p>
      ) : (
        <MultiSegmentGroup
          columns={1}
          variant="list"
          values={panel.chosenIds}
          onToggle={panel.onToggle}
          options={found.map((connection) => ({
            value: connection.id,
            label: connection.name,
            hint: `@${connection.chat_slug.toLowerCase()} · ${connectorHint(connection, intl)}`,
            icon: <ToolConnectorLogo logo={connection.provider_slug} name={connection.name} size="sm" />,
            action: (
              <EditLink
                href={`${TOOL_CONNECTORS_PATH}?tab=connected`}
                label={intl.formatMessage({ id: "chat.toolbar.connector_settings", defaultMessage: "{name} in Settings" }, { name: connection.name })}
              />
            ),
          }))}
          data-testid="connector-options"
        />
      )}
    </SearchedList>
  )
}

/** The pencil beside a row: opens that connector in Settings. */
function EditLink({ href, label }: { href: string; label: string }) {
  return (
    <Hint content={label} tapToOpen={false}>
      <Link
        href={href}
        aria-label={label}
        data-testid="connector-settings-link"
        className="tap-target flex size-7 items-center justify-center rounded-md text-dim outline-none hover:bg-glass-hover hover:text-ink focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Pencil className="size-3.5" aria-hidden />
      </Link>
    </Hint>
  )
}

function Loading() {
  const intl = useIntl()
  return (
    <div role="status" className="flex justify-center py-3">
      <Loader2 className="size-4 animate-spin text-faint" aria-hidden />
      <span className="sr-only">{intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}</span>
    </div>
  )
}

function EmptyNote({ text, children }: { text: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-1.5 rounded-md bg-seg-track px-3 py-3 text-center text-xs text-dim">
      <p>{text}</p>
      {children}
    </div>
  )
}

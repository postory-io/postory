"use client"

import { Loader2, Plug, RotateCw, Search } from "lucide-react"
import { useIntl } from "react-intl"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import { Input } from "@/components/ui/input"
import type { ToolConnectorCatalogEntry } from "@/services/toolConnectors"

import { catalogDescription } from "./catalogText"
import { ToolConnectorLogo } from "./ToolConnectorLogo"

interface ToolConnectorBrowseProps {
  entries: ToolConnectorCatalogEntry[]
  isLoading: boolean
  failed: boolean
  onRetry: () => void
  /** The search field is shown (its toggle sits beside the tabs). */
  searchOpen: boolean
  /** Escape in the field: close it and clear the query. */
  onSearchClose: () => void
  query: string
  onQueryChange: (query: string) => void
  /** The slug whose connect is starting (its button spins, the others wait). */
  starting: string | null
  /** The user has as many connections as the server allows. */
  atLimit: boolean
  onConnect: (entry: ToolConnectorCatalogEntry) => void
  /** A connected card's badge: its row on the Connected tab. */
  onOpenConnected: () => void
}

/** Browse: the catalog as cards — mark, name, one line of what it is for, Connect. */
export function ToolConnectorBrowse({ entries, isLoading, failed, onRetry, searchOpen, onSearchClose, query, onQueryChange, starting, atLimit, onConnect, onOpenConnected }: ToolConnectorBrowseProps) {
  const intl = useIntl()
  const searchLabel = intl.formatMessage({ id: "tool_connectors.search", defaultMessage: "Search connectors" })
  if (isLoading) {
    return (
      <div role="status" className="flex justify-center py-12">
        <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
        <span className="sr-only">{intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}</span>
      </div>
    )
  }
  if (failed) {
    return (
      <EmptyState
        icon={Plug}
        size="compact"
        title={intl.formatMessage({ id: "tool_connectors.catalog_failed", defaultMessage: "Couldn’t load connectors" })}
        action={
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RotateCw className="size-3.5" />
            {intl.formatMessage({ id: "tool_connectors.retry", defaultMessage: "Retry" })}
          </Button>
        }
        data-testid="tool-connectors-catalog-failed"
      />
    )
  }
  const q = query.trim().toLowerCase()
  const found = q ? entries.filter((e) => `${e.name} ${catalogDescription(intl, e)}`.toLowerCase().includes(q)) : entries
  return (
    <div className="space-y-4">
      {searchOpen && (
      <div className="relative max-w-sm">
        <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-faint" aria-hidden />
        <Input
          type="search"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder={searchLabel}
          aria-label={searchLabel}
          className="pl-9"
          onKeyDown={(e) => {
            if (e.key === "Escape") onSearchClose()
          }}
          autoFocus
          data-testid="tool-connectors-search"
        />
      </div>
      )}
      {found.length === 0 ? (
        <p role="status" className="py-10 text-center text-sm text-muted-foreground" data-testid="tool-connectors-no-match">
          {intl.formatMessage({ id: "tool_connectors.no_match", defaultMessage: "Nothing matches “{query}”" }, { query: query.trim() })}
        </p>
      ) : (
        <div className="@container">
          <div className="grid grid-cols-1 items-stretch gap-4 @max-xl:gap-2.5 @xl:grid-cols-2 @4xl:grid-cols-3" data-testid="tool-connectors-grid">
            {found.map((entry) => (
              <CatalogCard
                key={entry.slug}
                entry={entry}
                starting={starting === entry.slug}
                blocked={starting !== null || (atLimit && !entry.connection_id)}
                onConnect={() => onConnect(entry)}
                onOpenConnected={onOpenConnected}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function CatalogCard({ entry, starting, blocked, onConnect, onOpenConnected }: {
  entry: ToolConnectorCatalogEntry
  starting: boolean
  blocked: boolean
  onConnect: () => void
  onOpenConnected: () => void
}) {
  const intl = useIntl()
  const status = entry.connection_id ? entry.status : null
  // Connected, or connected with a tool change to review: its row on the Connected tab says what to do.
  const healthy = status === "connected" || status === "review"
  return (
    // A phone (one column): a compact row — logo, name over a two-line description, the button at the right — where
    // full cards ran the page ~5,000px long.
    <article
      className="flex min-w-0 flex-col gap-4 rounded-2xl border border-line2 bg-card p-5 shadow-card @max-xl:grid @max-xl:grid-cols-[auto_minmax(0,1fr)_auto] @max-xl:items-center @max-xl:gap-x-3 @max-xl:gap-y-0.5 @max-xl:p-4"
      data-testid="tool-connector-card"
      data-slug={entry.slug}
    >
      <div className="flex min-w-0 items-center gap-3 @max-xl:contents">
        <span className="flex shrink-0 @max-xl:row-span-2 @max-xl:self-start">
          <ToolConnectorLogo logo={entry.logo} name={entry.name} />
        </span>
        <h3 className="min-w-0 flex-1 truncate font-medium text-ink @max-xl:col-start-2 @max-xl:row-start-1">{entry.name}</h3>
        {healthy && (
          <button type="button" onClick={onOpenConnected} className="cursor-pointer rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring @max-xl:col-start-3 @max-xl:row-span-2 @max-xl:row-start-1">
            {status === "review" ? (
              <Badge variant="wait" data-testid="tool-connector-connected-badge">
                {intl.formatMessage({ id: "tool_connectors.status.review", defaultMessage: "Tool changed" })}
              </Badge>
            ) : (
              <Badge variant="run" data-testid="tool-connector-connected-badge">
                {intl.formatMessage({ id: "tool_connectors.status.connected", defaultMessage: "Connected" })}
              </Badge>
            )}
          </button>
        )}
      </div>
      <p className="flex-1 text-pretty text-sm leading-relaxed text-muted-foreground @max-xl:col-start-2 @max-xl:row-start-2 @max-xl:line-clamp-2 @max-xl:text-[13px] @max-xl:leading-snug">{catalogDescription(intl, entry)}</p>
      {!healthy && (
        <Button
          variant="outline"
          size="sm"
          className="self-start @max-xl:col-start-3 @max-xl:row-span-2 @max-xl:row-start-1 @max-xl:self-center"
          onClick={onConnect}
          disabled={blocked && !starting}
          aria-busy={starting || undefined}
          data-testid="tool-connector-connect"
        >
          {starting && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
          {status
            ? intl.formatMessage({ id: "tool_connectors.reconnect", defaultMessage: "Reconnect" })
            : intl.formatMessage({ id: "tool_connectors.connect", defaultMessage: "Connect" })}
        </Button>
      )}
    </article>
  )
}

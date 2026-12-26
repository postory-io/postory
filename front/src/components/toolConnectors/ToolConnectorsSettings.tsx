"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { CircleCheck, Loader2, Plug, Plus, RotateCw, Search, TriangleAlert, X } from "lucide-react"
import { useSearchParams } from "next/navigation"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { useAccessState } from "@/hooks/useAccessState"

import { SettingsSection } from "@/components/settings/SettingsSection"
import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useToolConnections } from "@/hooks/useToolConnections"
import { cn } from "@/lib/utils"
import {
  listToolConnectorCatalog,
  startToolConnection,
  type CustomToolConnector,
  type ToolConnection,
  type ToolConnectorCatalogEntry,
} from "@/services/toolConnectors"

import { ApiKeyConnectDialog } from "./ApiKeyConnectDialog"
import { CustomConnectorDialog } from "./CustomConnectorDialog"
import { ToolConnectionCard } from "./ToolConnectionCard"
import { ToolConnectorActivity } from "./ToolConnectorActivity"
import { ToolConnectorBrowse } from "./ToolConnectorBrowse"
import { ConnectConfirmDialog } from "./ConnectConfirmDialog"
import { ToolReviewDialog } from "./ToolReviewDialog"
import { TOOL_CONNECTORS_PATH, toolConnectorErrorToast } from "./toolConnectorText"

const TABS = ["browse", "connected", "activity"] as const
type Tab = (typeof TABS)[number]

/** What the callback page sends back in `?status=` (`app/settings/connectors/callback`). */
type Banner = "connected" | "denied" | "reconnect" | "error"
const BANNERS: Banner[] = ["connected", "denied", "reconnect", "error"]

/**
 * Settings → Connectors: the outside services the Postory Agent reads
 * from — Browse the catalog and connect, manage what is Connected (on/off, each tool's
 * policy, a tool change to review), and the Activity of calls. A chat turns a connector on
 * from its composer's Connectors tab.
 */
export function ToolConnectorsSettings() {
  const intl = useIntl()
  const params = useSearchParams()
  const conn = useToolConnections()
  const [catalog, setCatalog] = useState<ToolConnectorCatalogEntry[]>([])
  const [catalogLoading, setCatalogLoading] = useState(true)
  const [catalogFailed, setCatalogFailed] = useState(false)
  const [query, setQuery] = useState("")
  // The search field shows only once its button opens it (not always on screen).
  const [searchOpen, setSearchOpen] = useState(false)
  const closeSearch = () => {
    setSearchOpen(false)
    setQuery("")
  }
  const { isReadOnly, planFirst } = useAccessState()
  const [starting, setStarting] = useState<string | null>(null)
  const [customOpen, setCustomOpen] = useState<{ name: string; url: string; signIn: "oauth" | "api_key" } | null | false>(false)
  const [reviewing, setReviewing] = useState<string | null>(null)
  const [deepLink, setDeepLink] = useState<ToolConnectorCatalogEntry | null>(null)
  // A catalog connector that signs in with the user's API key (MiniMax): its key dialog.
  const [keyEntry, setKeyEntry] = useState<ToolConnectorCatalogEntry | null>(null)
  const [banner, setBanner] = useState<{ kind: Banner; name: string | null } | null>(null)

  const tabParam = params.get("tab")
  const [tab, setTab] = useState<Tab>(TABS.includes(tabParam as Tab) ? (tabParam as Tab) : "browse")
  const changeTab = (value: string) => {
    setTab(value as Tab)
    const next = new URLSearchParams(window.location.search)
    next.set("tab", value)
    window.history.replaceState(window.history.state, "", `${TOOL_CONNECTORS_PATH}?${next}`)
  }

  const loadCatalog = useCallback(async () => {
    setCatalogLoading(true)
    try {
      setCatalog(await listToolConnectorCatalog())
      setCatalogFailed(false)
    } catch {
      setCatalogFailed(true)
    } finally {
      setCatalogLoading(false)
    }
  }, [])
  useEffect(() => { void Promise.resolve().then(loadCatalog) }, [loadCatalog])

  // ?status= from the callback page: said once in the banner, then dropped from the address.
  // ?connect=<slug> (the agent's or an AI app's link): asks to connect that one once the catalog loads.
  const paramsRead = useRef(false)
  useEffect(() => {
    if (paramsRead.current || catalogLoading) return
    paramsRead.current = true
    const search = new URLSearchParams(window.location.search)
    const status = search.get("status")
    const slug = search.get("connect")
    const name = search.get("name")
    if (status && BANNERS.includes(status as Banner)) {
      const kind = status as Banner
      void Promise.resolve().then(() => {
        setBanner({ kind, name })
        if (kind === "connected") setTab("connected")
      })
    }
    const entry = slug ? catalog.find((e) => e.slug === slug) : undefined
    if (entry && entry.status !== "connected") void Promise.resolve().then(() => (entry.auth === "api_key" && !isReadOnly ? setKeyEntry(entry) : setDeepLink(entry)))
    if (status || slug || name) {
      for (const key of ["status", "connect", "name"]) search.delete(key)
      const rest = search.toString()
      window.history.replaceState(window.history.state, "", rest ? `${TOOL_CONNECTORS_PATH}?${rest}` : TOOL_CONNECTORS_PATH)
    }
  }, [catalogLoading, catalog, isReadOnly])

  const logoOf = useMemo(() => new Map(catalog.map((e) => [e.slug, e.logo])), [catalog])
  const atLimit = conn.loaded && conn.connections.length >= conn.limit

  /** The provider's page opens in this tab; a key or an open server is connected at once. */
  const begin = async (key: string, target: { slug: string; apiKey?: string } | { custom: CustomToolConnector }) => {
    setStarting(key)
    try {
      const answer = await startToolConnection(target)
      if (answer.status === "authorize" && answer.authorize_url) {
        window.location.assign(answer.authorize_url)
        return true
      }
      if (answer.connection) conn.put(answer.connection)
      void loadCatalog()
      toast.success(intl.formatMessage({ id: "tool_connectors.toast.connected", defaultMessage: "{name} connected" }, { name: answer.connection?.name ?? "" }))
      setTab("connected")
      setStarting(null)
      return true
    } catch (err) {
      setStarting(null)
      throw err
    }
  }

  const connectEntry = async (entry: ToolConnectorCatalogEntry) => {
    if (planFirst()) return
    if (entry.auth === "api_key") {
      setDeepLink(null)
      setKeyEntry(entry)
      return
    }
    try {
      await begin(entry.slug, { slug: entry.slug })
    } catch (err) {
      toolConnectorErrorToast(err, intl)
    }
  }

  const reconnect = (row: ToolConnection) => {
    if (planFirst()) return
    const entry = catalog.find((e) => e.slug === row.provider_slug)
    if (entry?.auth === "api_key") {
      setKeyEntry(entry)
      return
    }
    if (row.provider_slug !== "custom") {
      void (async () => {
        try {
          await begin(row.id, { slug: row.provider_slug })
        } catch (err) {
          toolConnectorErrorToast(err, intl)
        }
      })()
      return
    }
    setCustomOpen({ name: row.name, url: row.server_url, signIn: row.auth_kind === "api_key" ? "api_key" : "oauth" })
  }

  const reviewed = conn.connections.find((c) => c.id === reviewing) ?? null

  const addCustom = (
    <Button variant="outline" size="sm" onClick={() => { if (!planFirst()) setCustomOpen(null) }} disabled={atLimit} data-testid="tool-connectors-add-custom">
      <Plus className="size-4" />
      {intl.formatMessage({ id: "tool_connectors.custom.title", defaultMessage: "Add custom connector" })}
    </Button>
  )
  const trigger = "min-w-0 whitespace-normal px-2 text-center text-xs leading-tight sm:whitespace-nowrap sm:px-3 sm:text-sm"

  return (
    <SettingsSection
      title={intl.formatMessage({ id: "tool_connectors.title", defaultMessage: "Connectors" })}
      description={
        <>
          <p className="max-w-xl">
            {intl.formatMessage({ id: "tool_connectors.intro", defaultMessage: "Let the Postory Agent read your tools to make posts from what you keep there." })}
          </p>
          {atLimit && (
            <p className="mt-1 text-xs text-wait-text" data-testid="tool-connectors-limit">
              {intl.formatMessage({ id: "tool_connectors.limit_reached", defaultMessage: "{max} of {max} connected. Disconnect one to add another." }, { max: conn.limit })}
            </p>
          )}
        </>
      }
      actions={addCustom}
      contentClassName="space-y-4"
    >
      {banner && <StatusBanner kind={banner.kind} name={banner.name} onDismiss={() => setBanner(null)} />}
      <Tabs value={tab} onValueChange={changeTab}>
        <div className="mb-1.5 flex items-center gap-2">
        <TabsList className="grid h-auto w-full grid-cols-3 group-data-[orientation=horizontal]/tabs:h-auto sm:flex sm:w-fit sm:max-w-full sm:flex-wrap">
          <TabsTrigger value="browse" className={trigger} data-testid="tool-connectors-tab-browse">{intl.formatMessage({ id: "tool_connectors.tab.browse", defaultMessage: "Browse" })}</TabsTrigger>
          <TabsTrigger value="connected" className={trigger} data-testid="tool-connectors-tab-connected">
            {intl.formatMessage({ id: "tool_connectors.tab.connected", defaultMessage: "Connected" })}
            {conn.connections.length > 0 && <span className="tabular-nums text-faint">{conn.connections.length}</span>}
          </TabsTrigger>
          <TabsTrigger value="activity" className={trigger} data-testid="tool-connectors-tab-activity">{intl.formatMessage({ id: "tool_connectors.tab.activity", defaultMessage: "Activity" })}</TabsTrigger>
        </TabsList>
          {tab === "browse" && (
            <Button
              variant="ghost"
              size="icon"
              className="shrink-0 rounded-full text-dim hover:text-ink aria-pressed:bg-muted aria-pressed:text-ink"
              aria-label={intl.formatMessage({ id: "tool_connectors.search", defaultMessage: "Search connectors" })}
              aria-pressed={searchOpen}
              onClick={() => (searchOpen ? closeSearch() : setSearchOpen(true))}
              data-testid="tool-connectors-search-toggle"
            >
              <Search className="size-4" aria-hidden />
            </Button>
          )}
        </div>
        <TabsContent value="browse">
          <ToolConnectorBrowse
            entries={catalog}
            isLoading={catalogLoading}
            failed={catalogFailed}
            onRetry={() => void loadCatalog()}
            searchOpen={searchOpen}
            onSearchClose={closeSearch}
            query={query}
            onQueryChange={setQuery}
            starting={starting}
            atLimit={atLimit}
            onConnect={(entry) => void connectEntry(entry)}
            onOpenConnected={() => changeTab("connected")}
          />
        </TabsContent>
        <TabsContent value="connected">
          {conn.isLoading ? (
            <div role="status" className="flex justify-center py-12">
              <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
              <span className="sr-only">{intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}</span>
            </div>
          ) : conn.failed ? (
            <EmptyState
              icon={Plug}
              size="compact"
              title={intl.formatMessage({ id: "tool_connectors.connections_failed", defaultMessage: "Couldn’t load your connectors" })}
              action={
                <Button variant="outline" size="sm" onClick={() => void conn.refresh()}>
                  <RotateCw className="size-3.5" />
                  {intl.formatMessage({ id: "tool_connectors.retry", defaultMessage: "Retry" })}
                </Button>
              }
              data-testid="tool-connectors-connections-failed"
            />
          ) : conn.connections.length === 0 ? (
            <EmptyState
              icon={Plug}
              title={intl.formatMessage({ id: "tool_connectors.empty_title", defaultMessage: "Nothing connected yet" })}
              description={intl.formatMessage({ id: "tool_connectors.empty_description", defaultMessage: "Connect Notion, Canva or another tool you work in." })}
              action={
                <Button variant="accent" onClick={() => changeTab("browse")} data-testid="tool-connectors-browse">
                  {intl.formatMessage({ id: "tool_connectors.browse_cta", defaultMessage: "Browse connectors" })}
                </Button>
              }
              data-testid="tool-connectors-empty"
            />
          ) : (
            <div className="space-y-4" data-testid="tool-connections">
              {conn.connections.map((row) => (
                <ToolConnectionCard
                  key={row.id}
                  connection={row}
                  logo={logoOf.get(row.provider_slug)}
                  onEnabledChange={(on) => conn.setEnabled(row.id, on)}
                  onPolicyChange={(tool, policy) => conn.setPolicy(row.id, tool, policy)}
                  onReconnect={() => reconnect(row)}
                  onReview={() => setReviewing(row.id)}
                  onDisconnect={async () => {
                    await conn.disconnect(row.id)
                    void loadCatalog()
                  }}
                  reconnecting={starting === row.id}
                />
              ))}
            </div>
          )}
        </TabsContent>
        <TabsContent value="activity">
          {tab === "activity" && <ToolConnectorActivity />}
        </TabsContent>
      </Tabs>

      <CustomConnectorDialog
        open={customOpen !== false}
        onOpenChange={(open) => { if (!open) setCustomOpen(false) }}
        initial={customOpen || null}
        onSubmit={async (custom) => {
          await begin("custom", { custom })
          setCustomOpen(false)
        }}
      />
      <ApiKeyConnectDialog
        entry={keyEntry}
        onOpenChange={(open) => { if (!open) setKeyEntry(null) }}
        onSubmit={async (entry, apiKey) => {
          await begin(entry.slug, { slug: entry.slug, apiKey })
          setKeyEntry(null)
        }}
      />
      <ToolReviewDialog
        connection={reviewed}
        onOpenChange={(open) => { if (!open) setReviewing(null) }}
        onApprove={async () => {
          await conn.approveReview(reviewed!.id)
          setReviewing(null)
          toast.success(intl.formatMessage({ id: "tool_connectors.toast.approved", defaultMessage: "Tool changes approved" }))
        }}
        onKeepDisabled={async () => {
          await conn.setEnabled(reviewed!.id, false)
          setReviewing(null)
        }}
      />
      <ConnectConfirmDialog
        entry={deepLink}
        busy={starting !== null}
        onOpenChange={(open) => { if (!open) setDeepLink(null) }}
        onConnect={() => { if (deepLink) void connectEntry(deepLink) }}
      />
    </SettingsSection>
  )
}

/** The callback's outcome, above the tabs until dismissed. */
function StatusBanner({ kind, name, onDismiss }: { kind: Banner; name: string | null; onDismiss: () => void }) {
  const intl = useIntl()
  const good = kind === "connected"
  const text = (() => {
    switch (kind) {
      case "connected":
        return name
          ? intl.formatMessage({ id: "tool_connectors.banner.connected_named", defaultMessage: "{name} is connected. Use it in any chat: type @ to pick it, or just ask." }, { name })
          : intl.formatMessage({ id: "tool_connectors.banner.connected", defaultMessage: "Connected. Use it in any chat: type @ to pick it, or just ask." })
      case "denied":
        return intl.formatMessage({ id: "tool_connectors.banner.denied", defaultMessage: "You didn’t allow access, so nothing was connected." })
      case "reconnect":
        return intl.formatMessage({ id: "tool_connectors.banner.reconnect", defaultMessage: "That sign-in expired. Start the connect again." })
      default:
        return intl.formatMessage({ id: "tool_connectors.banner.error", defaultMessage: "The connect didn’t finish. Try again." })
    }
  })()
  const Icon = good ? CircleCheck : TriangleAlert
  return (
    <div
      role={good ? "status" : "alert"}
      className={cn(
        "flex items-start gap-3 rounded-xl border px-4 py-3 text-sm text-ink",
        good ? "border-run/40 bg-run/10" : kind === "error" ? "border-block/40 bg-block/10" : "border-wait/40 bg-wait/10",
      )}
      data-testid="tool-connectors-banner"
      data-kind={kind}
    >
      <Icon className={cn("mt-0.5 size-4 shrink-0", good ? "text-run-text" : kind === "error" ? "text-block-text" : "text-wait-text")} aria-hidden />
      <p className="min-w-0 flex-1">{text}</p>
      <button
        type="button"
        onClick={onDismiss}
        aria-label={intl.formatMessage({ id: "tool_connectors.banner.dismiss", defaultMessage: "Dismiss" })}
        className="tap-target -m-1 flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-md text-dim outline-none hover:text-ink focus-visible:ring-2 focus-visible:ring-ring"
      >
        <X className="size-4" aria-hidden />
      </button>
    </div>
  )
}

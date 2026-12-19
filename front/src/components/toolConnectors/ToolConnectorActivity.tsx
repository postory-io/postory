"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { Activity, Loader2, RotateCw } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import { TimeAgo } from "@/components/ui/time-ago"
import { reportClientError } from "@/lib/reportClientError"
import { listToolConnectorActivity, type ToolConnectorActivityItem } from "@/services/toolConnectors"

const PAGE = 50

/** What an event row says (`services/tool_connectors/logs.py` EVENT_KINDS); an unknown kind: its code. */
function eventText(kind: string, intl: IntlShape): string {
  switch (kind) {
    case "connected": return intl.formatMessage({ id: "tool_connectors.event.connected", defaultMessage: "Connected" })
    case "disconnected": return intl.formatMessage({ id: "tool_connectors.event.disconnected", defaultMessage: "Disconnected" })
    case "refresh_failed": return intl.formatMessage({ id: "tool_connectors.event.refresh_failed", defaultMessage: "Sign-in expired" })
    case "tool_changed": return intl.formatMessage({ id: "tool_connectors.event.tool_changed", defaultMessage: "Tools changed" })
    case "ssrf_refused": return intl.formatMessage({ id: "tool_connectors.event.ssrf_refused", defaultMessage: "Unsafe address refused" })
    case "snapshot_approved": return intl.formatMessage({ id: "tool_connectors.event.snapshot_approved", defaultMessage: "Tool changes approved" })
    default: return kind
  }
}

/** A call's decision (`ToolConnectorCall.decision`): auto, approved, denied, pending. */
function decisionText(decision: string | null | undefined, intl: IntlShape): string | null {
  switch (decision) {
    case "auto": return intl.formatMessage({ id: "tool_connectors.decision.auto", defaultMessage: "Allowed" })
    case "approved": return intl.formatMessage({ id: "tool_connectors.decision.approved", defaultMessage: "You approved" })
    case "denied": return intl.formatMessage({ id: "tool_connectors.decision.denied", defaultMessage: "You denied" })
    case "pending": return intl.formatMessage({ id: "tool_connectors.decision.pending", defaultMessage: "Waiting for you" })
    default: return null
  }
}

/** A call's outcome as a chip: done green, failed red, anything still open amber. */
function statusChip(status: string | null | undefined, intl: IntlShape): { text: string; variant: "run" | "wait" | "block" } | null {
  switch (status) {
    case null:
    case undefined:
      return null
    case "ok":
    case "done":
      return { text: intl.formatMessage({ id: "tool_connectors.call.done", defaultMessage: "Done" }), variant: "run" }
    case "error":
    case "failed":
    case "refused":
    case "timeout":
    case "tool_error":
      return { text: intl.formatMessage({ id: "tool_connectors.call.failed", defaultMessage: "Failed" }), variant: "block" }
    case "outcome_unknown":
      return { text: intl.formatMessage({ id: "tool_connectors.call.unknown", defaultMessage: "Result unknown" }), variant: "block" }
    case "approved":  // the card the user approved; its run is a row of its own
      return { text: intl.formatMessage({ id: "tool_connectors.call.approved", defaultMessage: "Approved" }), variant: "run" }
    case "denied":
      return { text: intl.formatMessage({ id: "tool_connectors.call.denied", defaultMessage: "Denied" }), variant: "wait" }
    case "expired":
      return { text: intl.formatMessage({ id: "tool_connectors.call.expired", defaultMessage: "Expired" }), variant: "wait" }
    case "stale":
      return { text: intl.formatMessage({ id: "tool_connectors.call.not_run", defaultMessage: "Not run" }), variant: "wait" }
    default:  // needs_approval, started
      return { text: intl.formatMessage({ id: "tool_connectors.call.pending", defaultMessage: "Waiting" }), variant: "wait" }
  }
}

/** Activity: the user's connector calls and events, newest first, a page at a time. */
export function ToolConnectorActivity() {
  const intl = useIntl()
  const [items, setItems] = useState<ToolConnectorActivityItem[]>([])
  const [next, setNext] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  const mounted = useRef(true)

  const load = useCallback(async (offset: number) => {
    setLoading(true)
    try {
      const page = await listToolConnectorActivity(offset, PAGE)
      if (!mounted.current) return
      setItems((prev) => (offset === 0 ? page.items : [...prev, ...page.items]))
      setNext(page.next_offset ?? null)
      setFailed(false)
    } catch (err) {
      reportClientError("Failed to load connector activity:", err)
      if (mounted.current) setFailed(true)
    } finally {
      if (mounted.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    mounted.current = true
    void Promise.resolve().then(() => load(0))
    return () => { mounted.current = false }
  }, [load])

  if (loading && items.length === 0) {
    return (
      <div role="status" className="flex justify-center py-12">
        <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
        <span className="sr-only">{intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}</span>
      </div>
    )
  }
  if (failed && items.length === 0) {
    return (
      <EmptyState
        icon={Activity}
        size="compact"
        title={intl.formatMessage({ id: "tool_connectors.activity_failed", defaultMessage: "Couldn’t load activity" })}
        action={
          <Button variant="outline" size="sm" onClick={() => void load(0)}>
            <RotateCw className="size-3.5" />
            {intl.formatMessage({ id: "tool_connectors.retry", defaultMessage: "Retry" })}
          </Button>
        }
        data-testid="tool-connectors-activity-failed"
      />
    )
  }
  if (items.length === 0) {
    return (
      <EmptyState
        icon={Activity}
        size="compact"
        title={intl.formatMessage({ id: "tool_connectors.activity_empty", defaultMessage: "No activity yet" })}
        description={intl.formatMessage({ id: "tool_connectors.activity_empty_hint", defaultMessage: "Calls the agent makes to your connectors show here." })}
        data-testid="tool-connectors-activity-empty"
      />
    )
  }
  return (
    <div className="space-y-4">
      <ul className="divide-y divide-line2 overflow-hidden rounded-2xl border border-line2 bg-card" data-testid="tool-connectors-activity">
        {items.map((item) => <ActivityRow key={`${item.type}-${item.id}`} item={item} />)}
      </ul>
      {failed && (
        <p role="alert" className="text-center text-sm text-block-text">
          {intl.formatMessage({ id: "tool_connectors.activity_failed", defaultMessage: "Couldn’t load activity" })}
        </p>
      )}
      {next !== null && (
        <div className="flex justify-center">
          <Button variant="outline" onClick={() => void load(next)} disabled={loading} data-testid="tool-connectors-activity-more">
            {loading && <Loader2 className="size-4 animate-spin" />}
            {intl.formatMessage({ id: "tool_connectors.activity_more", defaultMessage: "Show more" })}
          </Button>
        </div>
      )}
    </div>
  )
}

function ActivityRow({ item }: { item: ToolConnectorActivityItem }) {
  const intl = useIntl()
  const name = item.connection_name || intl.formatMessage({ id: "tool_connectors.activity_removed", defaultMessage: "Removed connector" })
  const call = item.type === "call"
  const chip = call ? statusChip(item.status, intl) : null
  const decision = call ? decisionText(item.decision, intl) : null
  const meta = [name, decision, call && item.duration_ms != null ? intl.formatMessage({ id: "tool_connectors.activity_ms", defaultMessage: "{ms, number} ms" }, { ms: item.duration_ms }) : null]
    .filter(Boolean)
  return (
    <li className="flex min-w-0 items-start gap-4 px-4 py-3" data-testid="tool-connectors-activity-row" data-type={item.type}>
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {call ? (
            <>
              <span className="min-w-0 font-mono text-[13px] font-medium text-ink [overflow-wrap:anywhere]">{item.tool}</span>
              {item.kind === "write" ? (
                <Badge variant="wait" size="sm">{intl.formatMessage({ id: "tool_connectors.kind.write", defaultMessage: "Write" })}</Badge>
              ) : (
                <Badge variant="secondary" size="sm">{intl.formatMessage({ id: "tool_connectors.kind.read", defaultMessage: "Read" })}</Badge>
              )}
              {chip && <Badge variant={chip.variant} size="sm">{chip.text}</Badge>}
            </>
          ) : (
            <span className="text-[13px] font-medium text-ink">{eventText(item.kind, intl)}</span>
          )}
        </div>
        <p className="mt-0.5 truncate text-xs text-muted-foreground">{meta.join(" · ")}</p>
        {call && item.error_code && <p className="mt-0.5 font-mono text-xs text-block-text [overflow-wrap:anywhere]">{item.error_code}</p>}
      </div>
      <TimeAgo date={item.created_at} className="shrink-0 text-xs text-faint" />
    </li>
  )
}

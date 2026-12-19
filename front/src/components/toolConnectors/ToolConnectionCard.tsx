"use client"

import { useMemo, useState } from "react"
import { ChevronDown, Loader2, Trash2 } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { toast } from "sonner"

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import type { ToolConnection, ToolConnectorPolicy } from "@/services/toolConnectors"

import { ToolConnectorLogo } from "./ToolConnectorLogo"
import { ToolPolicyList } from "./ToolPolicyList"
import { useToolConnectionDetail } from "./useToolConnectionDetail"
import { toolConnectorErrorToast } from "./toolConnectorText"

interface ToolConnectionCardProps {
  connection: ToolConnection
  /** The catalog's `logo` key for a catalog connection (a custom one has none). */
  logo?: string | null
  onEnabledChange: (on: boolean) => Promise<void>
  onPolicyChange: (tool: string, policy: ToolConnectorPolicy) => Promise<void>
  onReconnect: () => void
  onReview: () => void
  onDisconnect: () => Promise<void>
  /** A reconnect of this one is starting. */
  reconnecting?: boolean
}

/** What a status chip says, and its colour: green on, amber to act on, red broken. */
export function statusChip(status: ToolConnection["status"], intl: IntlShape): { text: string; variant: "run" | "wait" | "block" } {
  switch (status) {
    case "connected":
      return { text: intl.formatMessage({ id: "tool_connectors.status.connected", defaultMessage: "Connected" }), variant: "run" }
    case "reconnect":
      return { text: intl.formatMessage({ id: "tool_connectors.status.reconnect", defaultMessage: "Reconnect needed" }), variant: "wait" }
    case "review":
      return { text: intl.formatMessage({ id: "tool_connectors.status.review", defaultMessage: "Tool changed" }), variant: "wait" }
    default:
      return { text: intl.formatMessage({ id: "tool_connectors.status.error", defaultMessage: "Error" }), variant: "block" }
  }
}

/** The address a connection talks to, by its host: enough to tell two custom servers apart. */
function hostOf(url: string): string {
  try {
    return new URL(url).host
  } catch {
    return url
  }
}

/** One connection on the Connected tab: its status and the fix it needs, on/off, its tools and their policies, Disconnect. */
export function ToolConnectionCard({ connection, logo, onEnabledChange, onPolicyChange, onReconnect, onReview, onDisconnect, reconnecting = false }: ToolConnectionCardProps) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  // The tools' schemas and annotations: read when the list opens, never for the whole page.
  const { detail } = useToolConnectionDetail(open ? connection.id : null, connection.updated_at)
  const toolDetails = useMemo(() => (detail ? new Map(detail.tools.map((tool) => [tool.name, tool])) : undefined), [detail])
  const [toggling, setToggling] = useState(false)
  const [confirmDisconnect, setConfirmDisconnect] = useState(false)
  const [disconnecting, setDisconnecting] = useState(false)
  const chip = statusChip(connection.status, intl)
  const toolsId = `tool-connection-tools-${connection.id}`

  const toggle = async (on: boolean) => {
    setToggling(true)
    try {
      await onEnabledChange(on)
    } catch (err) {
      toolConnectorErrorToast(err, intl)
    } finally {
      setToggling(false)
    }
  }

  const disconnect = async () => {
    setDisconnecting(true)
    try {
      await onDisconnect()
      setConfirmDisconnect(false)
      toast.success(intl.formatMessage({ id: "tool_connectors.disconnected", defaultMessage: "{name} disconnected" }, { name: connection.name }))
    } catch (err) {
      toolConnectorErrorToast(err, intl)
    } finally {
      setDisconnecting(false)
    }
  }

  return (
    <article className="min-w-0 rounded-2xl border border-line2 bg-card shadow-card" data-testid="tool-connection-card" data-status={connection.status}>
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 p-5">
        <ToolConnectorLogo logo={logo} name={connection.name} />
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-2">
            <h3 className="min-w-0 truncate font-medium text-ink">{connection.name}</h3>
            <Badge variant={chip.variant} size="sm" data-testid="tool-connection-status">{chip.text}</Badge>
          </div>
          <p className="truncate font-mono text-xs text-faint">{hostOf(connection.server_url)}</p>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <label className="flex min-h-9 cursor-pointer items-center gap-2 rounded-lg px-2 text-[13px] text-dim">
            {toggling && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            {intl.formatMessage({ id: "tool_connectors.enabled", defaultMessage: "On" })}
            <Switch
              checked={connection.enabled}
              onCheckedChange={(on) => void toggle(on)}
              disabled={toggling}
              aria-label={intl.formatMessage({ id: "tool_connectors.enabled_named", defaultMessage: "Let the agent use {name}" }, { name: connection.name })}
              data-testid="tool-connection-enabled"
            />
          </label>
          <Hint content={intl.formatMessage({ id: "tool_connectors.disconnect", defaultMessage: "Disconnect" })} tapToOpen={false}>
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => setConfirmDisconnect(true)}
            aria-label={intl.formatMessage({ id: "tool_connectors.disconnect_named", defaultMessage: "Disconnect {name}" }, { name: connection.name })}
            className="text-muted-foreground hover:text-block-text"
            data-testid="tool-connection-disconnect"
          >
            <Trash2 className="size-4" />
          </Button>
          </Hint>
        </div>
      </div>

      {connection.status !== "connected" && (
        <StatusNote connection={connection} onReconnect={onReconnect} onReview={onReview} reconnecting={reconnecting} />
      )}

      <div className="border-t border-line2">
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          aria-controls={toolsId}
          className="flex min-h-11 w-full cursor-pointer items-center gap-2 px-5 text-left text-[13px] text-dim outline-none hover:text-ink focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          data-testid="tool-connection-tools-toggle"
        >
          <ChevronDown className={cn("size-4 transition-transform", open && "rotate-180")} aria-hidden />
          {intl.formatMessage({ id: "tool_connectors.tools_count", defaultMessage: "{count, plural, one {# tool} other {# tools}}" }, { count: connection.tools.length })}
        </button>
        {open && (
          <div id={toolsId} className="px-5 pb-4">
            <ToolPolicyList connectionName={connection.name} tools={connection.tools} onPolicyChange={onPolicyChange} details={toolDetails} />
          </div>
        )}
      </div>

      <AlertDialog open={confirmDisconnect} onOpenChange={(next) => { if (!next && !disconnecting) setConfirmDisconnect(false) }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "tool_connectors.disconnect_title", defaultMessage: "Disconnect {name}?" }, { name: connection.name })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({ id: "tool_connectors.disconnect_description", defaultMessage: "The agent stops using it in every chat. Its sign-in is deleted from Postory." })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={disconnecting}>{intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
            <Button variant="destructive" onClick={() => void disconnect()} disabled={disconnecting} data-testid="tool-connection-confirm-disconnect">
              {disconnecting && <Loader2 className="size-4 animate-spin" />}
              {intl.formatMessage({ id: "tool_connectors.disconnect", defaultMessage: "Disconnect" })}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </article>
  )
}

/** The line under a connection that needs something: what happened and the one button that fixes it. */
function StatusNote({ connection, onReconnect, onReview, reconnecting }: { connection: ToolConnection; onReconnect: () => void; onReview: () => void; reconnecting: boolean }) {
  const intl = useIntl()
  const review = connection.status === "review"
  const text = review
    ? intl.formatMessage({ id: "tool_connectors.note.review", defaultMessage: "Its tools changed. The agent can’t use it until you review them." })
    : connection.status === "reconnect"
      ? intl.formatMessage({ id: "tool_connectors.note.reconnect", defaultMessage: "Its sign-in expired. Reconnect to use it again." })
      : intl.formatMessage({ id: "tool_connectors.note.error", defaultMessage: "The last call to it failed. Reconnect if it keeps failing." })
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-line2 px-5 py-3" data-testid="tool-connection-note">
      <p className={cn("min-w-0 text-[13px]", connection.status === "error" ? "text-block-text" : "text-wait-text")}>{text}</p>
      {review ? (
        <Button variant="outline" size="sm" onClick={onReview} data-testid="tool-connection-review">
          {intl.formatMessage({ id: "tool_connectors.review", defaultMessage: "Review" })}
        </Button>
      ) : (
        <Button variant="outline" size="sm" onClick={onReconnect} disabled={reconnecting} data-testid="tool-connection-reconnect">
          {reconnecting && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
          {intl.formatMessage({ id: "tool_connectors.reconnect", defaultMessage: "Reconnect" })}
        </Button>
      )}
    </div>
  )
}

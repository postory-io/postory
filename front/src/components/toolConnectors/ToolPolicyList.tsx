"use client"

import { useState } from "react"
import { ChevronDown, Loader2, Lock, Search } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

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
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { cn } from "@/lib/utils"
import type { ToolConnectorPolicy, ToolConnectorTool, ToolConnectorToolDetail } from "@/services/toolConnectors"

import { ToolJsonText } from "./ToolJsonText"
import { toolConnectorErrorToast } from "./toolConnectorText"

/** A tool's Read or Write mark (Write: anything not declared read-only). */
export function ToolKindBadge({ tool }: { tool: Pick<ToolConnectorTool, "read_only"> }) {
  const intl = useIntl()
  return tool.read_only ? (
    <Badge variant="secondary" size="sm">{intl.formatMessage({ id: "tool_connectors.kind.read", defaultMessage: "Read" })}</Badge>
  ) : (
    <Badge variant="wait" size="sm">{intl.formatMessage({ id: "tool_connectors.kind.write", defaultMessage: "Write" })}</Badge>
  )
}

function policyLabels(intl: IntlShape): Record<ToolConnectorPolicy, string> {
  return {
    always: intl.formatMessage({ id: "tool_connectors.policy.always", defaultMessage: "Always allow" }),
    ask: intl.formatMessage({ id: "tool_connectors.policy.ask", defaultMessage: "Needs approval" }),
    off: intl.formatMessage({ id: "tool_connectors.policy.off", defaultMessage: "Off" }),
  }
}

/** A tool's inputs and hints, behind one toggle under its description. */
function ToolDetails({ tool, open, onOpenChange }: { tool: ToolConnectorToolDetail; open: boolean; onOpenChange: (open: boolean) => void }) {
  const intl = useIntl()
  return (
    <div className="mt-1.5">
      <button
        type="button"
        onClick={() => onOpenChange(!open)}
        aria-expanded={open}
        className="tap-target flex items-center gap-1 text-xs text-dim outline-none hover:text-ink focus-visible:underline"
        data-testid="tool-details-toggle"
      >
        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden />
        {intl.formatMessage({ id: "tool_connectors.tool_details", defaultMessage: "Inputs and hints" })}
      </button>
      {open && (
        <div className="mt-2 grid gap-2 lg:grid-cols-2" data-testid="tool-details">
          <div className="min-w-0">
            <p className="mb-1 text-xs text-faint">{intl.formatMessage({ id: "tool_connectors.review_field.input_schema", defaultMessage: "Inputs" })}</p>
            <ToolJsonText text={tool.input_schema_json} truncated={tool.input_schema_truncated} />
          </div>
          <div className="min-w-0">
            <p className="mb-1 text-xs text-faint">{intl.formatMessage({ id: "tool_connectors.review_field.annotations", defaultMessage: "Hints" })}</p>
            <ToolJsonText text={tool.annotations_json} truncated={tool.annotations_truncated} />
          </div>
        </div>
      )}
    </div>
  )
}

interface ToolPolicyListProps {
  connectionName: string
  tools: ToolConnectorTool[]
  onPolicyChange: (tool: string, policy: ToolConnectorPolicy) => Promise<void>
  /** Each tool's schema and annotations (the connection's detail, read on expand); none yet: no Details. */
  details?: ReadonlyMap<string, ToolConnectorToolDetail>
}

/**
 * A connection's tools: name, Read/Write, what it does, and when the agent may call it.
 * Always allow for a write tool is confirmed first; a tool that can delete always asks,
 * so its control is locked (the server refuses another policy for it: `policy_locked`).
 */
export function ToolPolicyList({ connectionName, tools, onPolicyChange, details }: ToolPolicyListProps) {
  const intl = useIntl()
  const [shownDetail, setShownDetail] = useState<string | null>(null)
  const labels = policyLabels(intl)
  const [saving, setSaving] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<ToolConnectorTool | null>(null)
  const [query, setQuery] = useState("")

  if (tools.length === 0) {
    return (
      <p className="rounded-lg bg-muted/40 px-3 py-3 text-center text-[13px] text-muted-foreground" data-testid="tool-connection-no-tools">
        {intl.formatMessage({ id: "tool_connectors.no_tools", defaultMessage: "This server offers no tools." })}
      </p>
    )
  }

  const save = async (tool: string, policy: ToolConnectorPolicy) => {
    setSaving(tool)
    try {
      await onPolicyChange(tool, policy)
    } catch (err) {
      toolConnectorErrorToast(err, intl)
    } finally {
      setSaving(null)
    }
  }

  const pick = (tool: ToolConnectorTool, policy: ToolConnectorPolicy) => {
    if (policy === tool.policy) return
    if (policy === "always" && !tool.read_only) {
      setConfirm(tool)
      return
    }
    void save(tool.name, policy)
  }

  // A server of many tools (Notion has 77): a filter over the list.
  const q = query.trim().toLowerCase()
  const shown = q ? tools.filter((t) => `${t.name} ${t.description}`.toLowerCase().includes(q)) : tools
  const filterLabel = intl.formatMessage({ id: "tool_connectors.tools_search", defaultMessage: "Search tools" })

  return (
    <>
      {tools.length > 10 && (
        <div className="relative mb-3 max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-faint" aria-hidden />
          <Input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={filterLabel} aria-label={filterLabel} className="h-9 pl-9" data-testid="tool-connection-tools-search" />
        </div>
      )}
      {shown.length === 0 && (
        <p role="status" className="py-6 text-center text-[13px] text-muted-foreground">
          {intl.formatMessage({ id: "tool_connectors.no_match", defaultMessage: "Nothing matches “{query}”" }, { query: query.trim() })}
        </p>
      )}
      <ul className={shown.length ? "divide-y divide-line2" : "hidden"} data-testid="tool-connection-tools">
        {shown.map((tool) => (
          <li key={tool.name} className="flex min-w-0 flex-col gap-2 px-4 py-3 sm:flex-row sm:items-start sm:gap-4" data-testid="tool-connection-tool" data-tool={tool.name}>
            <div className="min-w-0 flex-1">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="min-w-0 font-mono text-[13px] font-medium text-ink [overflow-wrap:anywhere]">{tool.name}</span>
                <ToolKindBadge tool={tool} />
              </div>
              {tool.description && (
                <p className="mt-1 line-clamp-2 text-[13px] leading-snug text-muted-foreground [overflow-wrap:anywhere]">
                  {tool.description}
                </p>
              )}
              {details?.get(tool.name) && (
                <ToolDetails
                  tool={details.get(tool.name)!}
                  open={shownDetail === tool.name}
                  onOpenChange={(open) => setShownDetail(open ? tool.name : null)}
                />
              )}
            </div>
            <div className="flex shrink-0 items-center gap-2 sm:w-44">
              {tool.destructive ? (
                <span
                  className="flex h-9 w-full items-center gap-2 rounded-lg border border-line2 bg-muted/40 px-3 text-[13px] text-dim"
                  data-testid="tool-policy-locked"
                >
                  <Lock className="size-3.5 shrink-0" aria-hidden />
                  {intl.formatMessage({ id: "tool_connectors.policy.locked", defaultMessage: "Always asks" })}
                </span>
              ) : (
                <Select value={tool.policy ?? (tool.read_only ? "always" : "ask")} onValueChange={(value) => pick(tool, value as ToolConnectorPolicy)} disabled={saving === tool.name}>
                  <SelectTrigger
                    size="sm"
                    className="h-9 text-[13px]"
                    aria-label={intl.formatMessage({ id: "tool_connectors.policy.label", defaultMessage: "When the agent may use {tool}" }, { tool: tool.name })}
                    data-testid="tool-policy-select"
                  >
                    {saving === tool.name && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {(["always", "ask", "off"] as const).map((value) => (
                      <SelectItem key={value} value={value}>{labels[value]}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </div>
          </li>
        ))}
      </ul>

      <AlertDialog open={!!confirm} onOpenChange={(next) => { if (!next) setConfirm(null) }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{intl.formatMessage({ id: "tool_connectors.always_title", defaultMessage: "Always allow this tool?" })}</AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage(
                { id: "tool_connectors.always_description", defaultMessage: "The agent will run {tool} without asking you. It can change data in {name}." },
                { tool: confirm?.name ?? "", name: connectionName },
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
            <Button
              variant="accent"
              onClick={() => {
                const tool = confirm
                setConfirm(null)
                if (tool) void save(tool.name, "always")
              }}
              data-testid="tool-policy-confirm-always"
            >
              {intl.formatMessage({ id: "tool_connectors.policy.always", defaultMessage: "Always allow" })}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}

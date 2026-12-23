"use client"

import { useState } from "react"
import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import type { ToolConnection, ToolConnectorFieldChange, ToolConnectorToolDetail } from "@/services/toolConnectors"

import { descriptionChange, jsonLineChange } from "./textChange"
import { CHANGE_MARK, ToolJsonText, type ChangeMark } from "./ToolJsonText"
import { ToolKindBadge } from "./ToolPolicyList"
import { useToolConnectionDetail } from "./useToolConnectionDetail"
import { toolConnectorErrorToast } from "./toolConnectorText"

interface ToolReviewDialogProps {
  connection: ToolConnection | null
  onOpenChange: (open: boolean) => void
  /** Approve: the server's new tool list becomes what the agent may use. */
  onApprove: () => Promise<void>
  /** Keep disabled: the connection is turned off and stays under review. */
  onKeepDisabled: () => Promise<void>
}

/**
 * "Tool changed — review": what the server's tools are now against what the user approved.
 * The agent sees only the approved list (the broker refuses a changed tool), so nothing
 * changes until Approve.
 */
export function ToolReviewDialog({ connection, onOpenChange, onApprove, onKeepDisabled }: ToolReviewDialogProps) {
  const intl = useIntl()
  return (
    <ResponsiveModal open={!!connection} onOpenChange={onOpenChange} variant="dialog">
      <ResponsiveModalContent className="md:max-w-2xl" data-testid="tool-review">
        <ResponsiveModalHeader className="px-0 text-left md:px-6 md:pt-6">
          <ResponsiveModalTitle className="text-lg">
            {intl.formatMessage({ id: "tool_connectors.review_title", defaultMessage: "Review tool changes in {name}" }, { name: connection?.name ?? "" })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription>
            {intl.formatMessage({ id: "tool_connectors.review_description", defaultMessage: "The agent can’t use any of this connector’s tools until you approve these changes." })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>
        {connection && <ReviewBody connection={connection} onApprove={onApprove} onKeepDisabled={onKeepDisabled} />}
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}

function ReviewBody({ connection, onApprove, onKeepDisabled }: { connection: ToolConnection; onApprove: () => Promise<void>; onKeepDisabled: () => Promise<void> }) {
  const intl = useIntl()
  const [busy, setBusy] = useState<"approve" | "keep" | null>(null)
  const { detail, failed, loading, retry } = useToolConnectionDetail(connection.id, connection.updated_at)
  const before = new Map((detail?.tools ?? []).map((t) => [t.name, t]))
  const after = new Map((detail?.pending_tools ?? []).map((t) => [t.name, t]))
  const review = detail?.review ?? { ...(connection.review ?? { added: [], removed: [], changed: [] }), changes: [] }

  const run = async (which: "approve" | "keep") => {
    setBusy(which)
    try {
      await (which === "approve" ? onApprove() : onKeepDisabled())
    } catch (err) {
      toolConnectorErrorToast(err, intl)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pt-4 md:px-6" data-testid="tool-review-list">
        {loading && (
          <p role="status" className="flex items-center gap-2 py-6 text-[13px] text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden />
            {intl.formatMessage({ id: "tool_connectors.review_loading", defaultMessage: "Loading the changes…" })}
          </p>
        )}
        {failed && (
          <div role="alert" className="flex flex-wrap items-center gap-3 py-4 text-[13px] text-block-text" data-testid="tool-review-failed">
            {intl.formatMessage({ id: "tool_connectors.review_failed", defaultMessage: "Couldn’t load the changes." })}
            <Button variant="outline" size="sm" onClick={retry}>
              {intl.formatMessage({ id: "tool_connectors.retry", defaultMessage: "Retry" })}
            </Button>
          </div>
        )}
        {detail && review.changes.map((change) => (
          <ChangedTool key={change.name} name={change.name} fields={change.fields} before={before.get(change.name)} after={after.get(change.name)} />
        ))}
        {detail && review.added.map((name) => (
          <ToolRow key={name} tool={after.get(name)} name={name} change="added" />
        ))}
        {detail && review.removed.map((name) => (
          <ToolRow key={name} tool={before.get(name)} name={name} change="removed" />
        ))}
      </div>
      <div className="flex flex-col-reverse gap-2 pt-5 sm:flex-row sm:justify-end md:px-6 md:pb-6">
        <Button variant="outline" onClick={() => void run("keep")} disabled={busy !== null} data-testid="tool-review-keep">
          {busy === "keep" && <Loader2 className="size-4 animate-spin" />}
          {intl.formatMessage({ id: "tool_connectors.review_keep", defaultMessage: "Keep disabled" })}
        </Button>
        <Button variant="accent" onClick={() => void run("approve")} disabled={busy !== null || !detail} data-testid="tool-review-approve">
          {busy === "approve" && <Loader2 className="size-4 animate-spin" />}
          {intl.formatMessage({ id: "tool_connectors.review_approve", defaultMessage: "Approve changes" })}
        </Button>
      </div>
    </div>
  )
}

function ChangeBadge({ change }: { change: "added" | "removed" | "changed" }) {
  const intl = useIntl()
  if (change === "added") return <Badge variant="wait" size="sm">{intl.formatMessage({ id: "tool_connectors.review_added", defaultMessage: "New" })}</Badge>
  if (change === "removed") return <Badge variant="secondary" size="sm">{intl.formatMessage({ id: "tool_connectors.review_removed", defaultMessage: "Removed" })}</Badge>
  return <Badge variant="wait" size="sm">{intl.formatMessage({ id: "tool_connectors.review_changed", defaultMessage: "Changed" })}</Badge>
}

function ToolRow({ tool, name, change }: { tool?: ToolConnectorToolDetail; name: string; change: "added" | "removed" }) {
  return (
    <section className="rounded-xl border border-line2 px-4 py-3" data-testid="tool-review-item" data-change={change}>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <span className="min-w-0 font-mono text-[13px] font-medium text-ink [overflow-wrap:anywhere]">{name}</span>
        <ChangeBadge change={change} />
        {tool && <ToolKindBadge tool={tool} />}
      </div>
      {tool?.description && <p className="mt-1 text-[13px] leading-snug text-muted-foreground [overflow-wrap:anywhere]">{tool.description}</p>}
    </section>
  )
}

/**
 * A changed tool: each field that differs, what the user approved beside what the server says now —
 * its description as text, its inputs and hints as the JSON the server sent.
 */
function ChangedTool({ name, fields, before, after }: {
  name: string
  fields: ToolConnectorFieldChange[]
  before?: ToolConnectorToolDetail
  after?: ToolConnectorToolDetail
}) {
  const intl = useIntl()
  const fieldLabel: Record<ToolConnectorFieldChange["field"], string> = {
    description: intl.formatMessage({ id: "tool_connectors.review_field.description", defaultMessage: "What it does" }),
    input_schema: intl.formatMessage({ id: "tool_connectors.review_field.input_schema", defaultMessage: "Inputs" }),
    annotations: intl.formatMessage({ id: "tool_connectors.review_field.annotations", defaultMessage: "Hints" }),
  }
  const approved = intl.formatMessage({ id: "tool_connectors.review_approved", defaultMessage: "Approved" })
  const now = intl.formatMessage({ id: "tool_connectors.review_now", defaultMessage: "Now" })
  // Each side shows where it differs: a description's changed words in their context, a JSON text's changed lines.
  const side = (field: ToolConnectorFieldChange, which: "old" | "new") => {
    const text = which === "old" ? field.old : field.new
    const truncated = which === "old" ? field.old_truncated : field.new_truncated
    const testId = which === "old" ? "tool-review-before" : "tool-review-after"
    const mark: ChangeMark = which === "old" ? "removed" : "added"
    const change = field.field === "description" ? descriptionChange(field.old, field.new) : jsonLineChange(field.old, field.new)
    const parts = which === "old" ? change.before : change.after
    return (
      <div className="min-w-0" data-testid={testId}>
        <span className="mb-1 block text-xs text-faint">{which === "old" ? approved : now}</span>
        {field.field === "description" ? (
          <p className="rounded-lg bg-muted/40 px-3 py-2 text-[13px] leading-snug text-ink [overflow-wrap:anywhere]">
            {text ? parts.map((part, i) => (
              part.changed ? <mark key={i} className={CHANGE_MARK[mark]} data-changed>{part.text}</mark> : <span key={i}>{part.text}</span>
            )) : "—"}
          </p>
        ) : (
          <ToolJsonText text={text} truncated={truncated} lines={parts} mark={mark} />
        )}
      </div>
    )
  }
  return (
    <section className="rounded-xl border border-line2 px-4 py-3" data-testid="tool-review-item" data-change="changed">
      <div className="mb-2 flex min-w-0 flex-wrap items-center gap-2">
        <span className="min-w-0 font-mono text-[13px] font-medium text-ink [overflow-wrap:anywhere]">{name}</span>
        <ChangeBadge change="changed" />
        {after && <ToolKindBadge tool={after} />}
        {after?.destructive && !before?.destructive && (
          <Badge variant="block" size="sm">{intl.formatMessage({ id: "tool_connectors.review_destructive", defaultMessage: "Can delete" })}</Badge>
        )}
      </div>
      <div className="flex flex-col gap-3">
        {fields.map((field) => (
          <div key={field.field} data-testid="tool-review-field" data-field={field.field}>
            <p className="mb-1.5 text-xs font-medium text-dim">{fieldLabel[field.field]}</p>
            <div className="grid gap-2 sm:grid-cols-2">
              {side(field, "old")}
              {side(field, "new")}
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowUpRight, Check, X } from "lucide-react";
import { useIntl, type IntlShape } from "react-intl";

import { formatSlotTime } from "@/components/studio/workspace/placementText";
import { ToolConnectorLogo } from "@/components/toolConnectors/ToolConnectorLogo";
import { TOOL_CONNECTORS_PATH } from "@/components/toolConnectors/toolConnectorText";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ActionCard, ConnectorDecision } from "@/types/session";

export interface ConnectorApprovalCardProps {
  card: ActionCard;
  /** The newest reply's, and the chat is the viewer's: only then do its buttons run. */
  live: boolean;
  disabled?: boolean;
  /** Its button was pressed and the click's turn is running. */
  sending?: boolean;
  onDecide?: (card: ActionCard, decision: ConnectorDecision, label: string) => void;
}

/** The call's arguments as the tool gets them: one line a top-level field, its value as text. */
function argRows(args: Record<string, unknown>): Array<{ key: string; value: string }> {
  return Object.entries(args).map(([key, value]) => ({
    key,
    value: typeof value === "string" ? value : JSON.stringify(value),
  }));
}

/** Postory's own field names the card says in words; any other is its name spelled out ("first_comment" → "First comment"). */
function ownFieldName(key: string, intl: IntlShape): string {
  switch (key) {
    case "at":
      return intl.formatMessage({ id: "studio.connector_card.field.at", defaultMessage: "When" });
    case "targets":
      return intl.formatMessage({ id: "studio.connector_card.field.targets", defaultMessage: "Posts" });
    case "target":
      return intl.formatMessage({ id: "studio.connector_card.field.target", defaultMessage: "Post" });
    case "accounts":
      return intl.formatMessage({ id: "studio.connector_card.field.accounts", defaultMessage: "Accounts" });
    case "networks":
      return intl.formatMessage({ id: "studio.connector_card.field.networks", defaultMessage: "Networks" });
    case "settings":
      return intl.formatMessage({ id: "studio.connector_card.field.settings", defaultMessage: "Settings" });
    case "text":
      return intl.formatMessage({ id: "studio.connector_card.field.text", defaultMessage: "Text" });
    default: {
      const words = key.replace(/_/g, " ").trim();
      return /^\d+\. /.test(words) ? words : words.charAt(0).toUpperCase() + words.slice(1);
    }
  }
}

/** A value of Postory's own change as words: a list one item after another, a group its fields named. */
function ownValue(value: unknown, intl: IntlShape): string {
  if (Array.isArray(value)) return value.map((item) => ownValue(item, intl)).join(", ");
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    // A network setting ({key, value}) reads as the setting it sets.
    if (typeof record.key === "string" && "value" in record) {
      return `${ownFieldName(record.key, intl)}: ${ownValue(record.value, intl)}`;
    }
    return Object.entries(record).map(([key, item]) => `${ownFieldName(key, intl)}: ${ownValue(item, intl)}`).join("; ");
  }
  return String(value ?? "");
}

/** Postory's own held change (no connection): its fields by name, its values as words, its times as the chat's. */
function ownRows(args: Record<string, unknown>, intl: IntlShape): Array<{ key: string; value: string }> {
  return Object.entries(withTimes(args, intl) as Record<string, unknown>).map(([key, value]) => ({
    key: ownFieldName(key, intl),
    value: ownValue(value, intl),
  }));
}

/** An instant the server wrote with its zone ("2026-12-20T09:00:00+00:00"). */
const INSTANT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/;

/** Postory's own held changes (no connection): each time in them as the chat shows a scheduled time, in the
 * reader's zone and locale. A connector's arguments stay exactly as the tool gets them. */
function withTimes(value: unknown, intl: IntlShape): unknown {
  if (typeof value === "string") return INSTANT.test(value) ? formatSlotTime(value, intl) : value;
  if (Array.isArray(value)) return value.map((item) => withTimes(item, intl));
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, withTimes(item, intl)]));
  }
  return value;
}

/** What a settled card says in place of its buttons. */
function settledText(status: string, intl: IntlShape): { text: string; done: boolean } | null {
  switch (status) {
    case "approved":
    case "executing":
    case "done":
      return { text: intl.formatMessage({ id: "studio.connector_card.approved", defaultMessage: "Approved" }), done: true };
    case "denied":
      return { text: intl.formatMessage({ id: "studio.connector_card.denied", defaultMessage: "Denied" }), done: false };
    case "stale":
      return { text: intl.formatMessage({ id: "studio.connector_card.stale", defaultMessage: "The tool changed since. Ask again." }), done: false };
    case "failed":
      return { text: intl.formatMessage({ id: "studio.connector_card.failed", defaultMessage: "It didn’t run." }), done: false };
    case "expired":
      return { text: intl.formatMessage({ id: "studio.connector_card.expired", defaultMessage: "Expired. Ask again." }), done: false };
    case "gone":
      return { text: intl.formatMessage({ id: "studio.connector_card.gone", defaultMessage: "No longer available." }), done: false };
    default:
      return null;
  }
}

/**
 * A write the agent asked a connected tool for, under the reply: the
 * connector and its tool, the exact arguments it runs with, then Approve, Always allow (never
 * for a destructive tool) and Deny. Each button is a turn of its own; nothing runs before it.
 */
export function ConnectorApprovalCard({ card, live, disabled, sending, onDecide }: ConnectorApprovalCardProps) {
  const intl = useIntl();
  const call = card.connectorCall;
  const expiresAt = card.expiresAt ? Date.parse(card.expiresAt) : NaN;
  const [lapsed, setLapsed] = useState(false);
  useEffect(() => {
    if (!live || Number.isNaN(expiresAt)) return;
    // Expired when its hour runs out, never on a clock read in render.
    const timer = setTimeout(() => setLapsed(true), Math.max(0, expiresAt - Date.now()));
    return () => clearTimeout(timer);
  }, [live, expiresAt]);
  if (!call) return null;

  const status = call.status === "pending" && lapsed ? "expired" : call.status;
  const settled = settledText(status, intl);
  const rows = call.connectionId ? argRows(call.args) : ownRows(call.args, intl);
  const labels: Record<ConnectorDecision, string> = {
    approve: intl.formatMessage({ id: "studio.connector_card.approve", defaultMessage: "Approve" }),
    approve_always: intl.formatMessage({ id: "studio.connector_card.always", defaultMessage: "Always allow" }),
    deny: intl.formatMessage({ id: "studio.connector_card.deny", defaultMessage: "Deny" }),
  };
  const canDecide = status === "pending" && live && !!onDecide && !!card.offerId;
  const decide = (decision: ConnectorDecision) => onDecide?.(card, decision, labels[decision]);

  return (
    <div
      data-testid="action-connector-approval"
      data-status={status}
      className="my-1.5 flex w-full max-w-[88%] flex-col gap-3 rounded-xl border border-line2 bg-card p-3 shadow-card"
    >
      <div className="flex min-w-0 items-center gap-2.5">
        <ToolConnectorLogo logo={call.providerSlug} name={call.connector} size="sm" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-ink">
            {intl.formatMessage(
              { id: "studio.connector_card.title", defaultMessage: "Run {tool} in {connector}?" },
              { tool: call.tool, connector: call.connector },
            )}
          </p>
        </div>
        {call.destructive ? (
          <Badge variant="block" size="sm">{intl.formatMessage({ id: "studio.connector_card.destructive", defaultMessage: "Can delete" })}</Badge>
        ) : (
          <Badge variant="wait" size="sm">{intl.formatMessage({ id: "tool_connectors.kind.write", defaultMessage: "Write" })}</Badge>
        )}
      </div>

      {rows.length > 0 && (
        <dl className="flex max-h-48 flex-col gap-1 overflow-y-auto rounded-lg bg-muted/40 px-3 py-2 text-[13px] leading-snug" data-testid="connector-call-args">
          {rows.map((row) => (
            <div key={row.key} className="flex min-w-0 gap-2">
              <dt className={cn("w-24 shrink-0 truncate text-xs leading-[1.4rem] text-faint", call.connectionId && "font-mono")}>{row.key}</dt>
              <dd className="line-clamp-3 min-w-0 whitespace-pre-wrap break-words text-ink">{row.value}</dd>
            </div>
          ))}
        </dl>
      )}

      {settled ? (
        <p className={cn("flex items-center gap-1.5 text-[13px]", settled.done ? "text-ink" : "text-dim")}>
          {settled.done
            ? <Check className="size-3.5 text-spot-text" aria-hidden />
            : <X className="size-3.5 text-faint" aria-hidden />}
          {settled.text}
        </p>
      ) : canDecide ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" disabled={disabled || sending} onClick={() => decide("approve")} data-testid="connector-approve">
            {labels.approve}
          </Button>
          {call.canAlways && (
            <Button size="sm" variant="outline" disabled={disabled || sending} onClick={() => decide("approve_always")} data-testid="connector-approve-always">
              {labels.approve_always}
            </Button>
          )}
          <Button size="sm" variant="ghost" disabled={disabled || sending} onClick={() => decide("deny")} data-testid="connector-deny">
            {labels.deny}
          </Button>
          {/* Postory's own changes held for a click (agent_v2/click_gate) name no connection: no tool settings. */}
          {call.connectionId && (
            <Link href={`${TOOL_CONNECTORS_PATH}?tab=connected`} className="group/manage ml-auto flex items-center gap-1 text-xs text-dim hover:text-ink">
              {intl.formatMessage({ id: "studio.connector_card.manage", defaultMessage: "Tool settings" })}
              <ArrowUpRight className="size-3 text-faint transition-colors group-hover/manage:text-spot-text" aria-hidden />
            </Link>
          )}
        </div>
      ) : (
        <p className="text-[13px] text-dim">
          {intl.formatMessage({ id: "studio.connector_card.inactive", defaultMessage: "Not run. A later reply replaced this request." })}
        </p>
      )}
    </div>
  );
}

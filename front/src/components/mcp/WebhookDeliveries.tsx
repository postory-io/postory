"use client";

import { useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { Loader2, RefreshCw } from "lucide-react";

import { deliveryErrorLabel, eventLabel } from "@/components/mcp/webhookText";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { TimeAgo } from "@/components/ui/time-ago";
import { listWebhookDeliveries, type WebhookDelivery } from "@/services/webhooks";

const STATUS_VARIANT = { succeeded: "run", pending: "wait", failed: "block", abandoned: "default" } as const;

/**
 * A webhook's delivery log, newest first (the server keeps 30 days): each
 * event's status, the endpoint's answer (a status code or why there was none),
 * how many attempts, and when a pending one is retried. `version` changes when
 * the parent sent a test, so the new row shows without a click.
 */
export function WebhookDeliveries({ webhookId, version }: { webhookId: string; version: number }) {
  const intl = useIntl();
  const [rows, setRows] = useState<WebhookDelivery[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    listWebhookDeliveries(webhookId)
      .then((answer) => {
        if (!active) return;
        setRows(answer.deliveries);
        setFailed(false);
      })
      .catch((error) => {
        console.error("Could not load webhook deliveries", error);
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, [webhookId, version, reload]);

  const statusText = (row: WebhookDelivery) =>
    ({
      succeeded: intl.formatMessage({ id: "mcp.webhooks.status.succeeded", defaultMessage: "Delivered" }),
      pending: intl.formatMessage({ id: "mcp.webhooks.status.pending", defaultMessage: "Retrying" }),
      failed: intl.formatMessage({ id: "mcp.webhooks.status.failed", defaultMessage: "Failed" }),
      abandoned: intl.formatMessage({ id: "mcp.webhooks.status.abandoned", defaultMessage: "Stopped" }),
    })[row.status];

  const answer = (row: WebhookDelivery) => {
    if (row.last_status_code !== null) return `HTTP ${row.last_status_code}`;
    if (row.last_error) return deliveryErrorLabel(intl, row.last_error);
    return "—";
  };

  return (
    <div className="flex flex-col gap-2 border-t pt-3" data-testid="webhook-deliveries">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-sm font-medium">
          {intl.formatMessage({ id: "mcp.webhooks.deliveries", defaultMessage: "Recent deliveries" })}
        </h4>
        <Button variant="ghost" size="sm" onClick={() => setReload((n) => n + 1)} data-testid="webhook-deliveries-refresh">
          <RefreshCw className="mr-1.5 size-3.5" aria-hidden="true" />
          {intl.formatMessage({ id: "mcp.webhooks.refresh", defaultMessage: "Refresh" })}
        </Button>
      </div>
      {failed ? (
        <p role="alert" className="text-xs text-block-text">
          {intl.formatMessage({ id: "mcp.webhooks.deliveries_error", defaultMessage: "Could not load the deliveries." })}
        </p>
      ) : rows === null ? (
        <Loader2 className="size-4 animate-spin text-muted-foreground" aria-hidden="true" />
      ) : rows.length === 0 ? (
        <p className="text-xs text-muted-foreground" data-testid="webhook-deliveries-empty">
          {intl.formatMessage({
            id: "mcp.webhooks.deliveries_empty",
            defaultMessage: "Nothing sent yet. Send a test to check your endpoint.",
          })}
        </p>
      ) : (
        <ul className="flex flex-col divide-y text-xs">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2" data-testid="webhook-delivery-row">
              <Badge variant={STATUS_VARIANT[row.status]} size="sm" data-testid="webhook-delivery-status">
                {statusText(row)}
              </Badge>
              <span className="min-w-0 font-medium">{eventLabel(intl, row.event_type)}</span>
              <span className="font-mono text-muted-foreground" data-testid="webhook-delivery-answer">{answer(row)}</span>
              {row.attempt > 1 && (
                <span className="text-muted-foreground">
                  {intl.formatMessage(
                    { id: "mcp.webhooks.attempts", defaultMessage: "{count} attempts" },
                    { count: row.attempt },
                  )}
                </span>
              )}
              {row.status === "pending" && row.next_attempt_at && (
                <span className="text-muted-foreground" data-testid="webhook-delivery-retry">
                  {intl.formatMessage({ id: "mcp.webhooks.next_retry", defaultMessage: "next try" })}{" "}
                  {intl.formatDate(row.next_attempt_at, { dateStyle: "short", timeStyle: "short" })}
                </span>
              )}
              {row.created_at && (
                <span className="ml-auto text-muted-foreground">
                  <TimeAgo date={row.created_at} />
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

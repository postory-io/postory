"use client";

import { useState, type FormEvent } from "react";
import { useIntl } from "react-intl";
import { Loader2, Webhook as WebhookIcon } from "lucide-react";

import { BiggerPlanLink } from "@/components/billing/plans/BiggerPlanLink";
import { WebhookDeliveries } from "@/components/mcp/WebhookDeliveries";
import { WebhookFields } from "@/components/mcp/WebhookFields";
import { webhookChange, type WebhookChange, type WebhookFieldValues } from "@/components/mcp/webhookChange";
import { eventLabel } from "@/components/mcp/webhookText";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import type { Webhook, WebhookEventType } from "@/services/webhooks";
import { cloudLines } from "@/lib/cloudLines";

type Confirm = "rotate" | "delete" | null;

/**
 * One webhook: its URL and events, on or off (and why, when Postory turned it
 * off), and Send test · Deliveries · Edit · Rotate secret · Turn off/on ·
 * Delete. Edit swaps the read view for the URL, name and events, prefilled;
 * the secret, on/off state and delivery log stay. Rotate and Delete are behind
 * a confirm: both break the receiver until it is updated. `version` reloads
 * the open delivery log after a test.
 */
export function WebhookCard({
  webhook,
  available,
  busy,
  version,
  onTest,
  onEdit,
  onToggle,
  onRotate,
  onDelete,
}: {
  webhook: Webhook;
  /** The server's `available_events`, the edit form's boxes. */
  available: WebhookEventType[];
  busy: boolean;
  version: number;
  onTest: () => Promise<void>;
  /** Saves the change; false (refused) keeps the form open with what was typed. */
  onEdit: (change: WebhookChange) => Promise<boolean>;
  onToggle: () => Promise<void>;
  onRotate: () => Promise<void>;
  onDelete: () => Promise<void>;
}) {
  const intl = useIntl();
  const [confirm, setConfirm] = useState<Confirm>(null);
  const [showLog, setShowLog] = useState(false);
  const [editing, setEditing] = useState(false);

  const offReason = {
    user: intl.formatMessage({ id: "mcp.webhooks.off.user", defaultMessage: "Turned off." }),
    revoked: intl.formatMessage({
      // Not who made it: a key or an agent that gives the webhook a new address takes it over.
      id: "mcp.webhooks.off.access_ended",
      defaultMessage: "Turned off when the AI agent or API key that set it up lost access.",
    }),
    gone: intl.formatMessage({
      id: "mcp.webhooks.off.gone",
      defaultMessage: "Turned off: the endpoint answered 410 Gone.",
    }),
    failing: intl.formatMessage({
      id: "mcp.webhooks.off.failing",
      defaultMessage: "Turned off: every delivery failed for 3 days.",
    }),
    plan: cloudLines.webhookOffPlan?.(intl.formatMessage),
  }[webhook.disabled_reason ?? "user"];

  const events = intl.formatList(webhook.events.map((event) => eventLabel(intl, event)), { type: "unit", style: "short" });

  return (
    <Card data-testid="webhook-card">
      <CardContent className="@container flex flex-col gap-3">
        {editing ? (
          <WebhookEditForm
            webhook={webhook}
            available={available}
            busy={busy}
            onSave={async (change) => {
              if (await onEdit(change)) setEditing(false);
            }}
            onCancel={() => setEditing(false)}
          />
        ) : (
          // Six buttons take 560px: beside them on a tablet the address broke into one word a line.
          <div className="flex flex-col gap-3 @3xl:flex-row @3xl:items-start @3xl:justify-between">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <WebhookIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="min-w-0 truncate text-sm font-medium">{webhook.name}</span>
                <Badge variant={webhook.is_enabled ? "run" : "default"} size="sm" data-testid="webhook-state">
                  {webhook.is_enabled
                    ? intl.formatMessage({ id: "mcp.webhooks.on", defaultMessage: "On" })
                    : intl.formatMessage({ id: "mcp.webhooks.off", defaultMessage: "Off" })}
                </Badge>
                {(webhook.created_via === "api" || webhook.created_via === "mcp") && (
                  <Badge variant="outline" size="sm" data-testid="webhook-via">
                    {webhook.created_via === "api"
                      ? intl.formatMessage({ id: "mcp.webhooks.via_key", defaultMessage: "API key" })
                      : intl.formatMessage({ id: "mcp.webhooks.via_agent", defaultMessage: "AI agent" })}
                  </Badge>
                )}
              </div>
              {/* A receiver's URL is often its own secret (Slack, n8n, Zapier). */}
              <p className="ph-no-capture mt-1 break-all font-mono text-xs text-muted-foreground" data-testid="webhook-url-display">
                {webhook.url}
              </p>
              <p className="mt-1 break-words text-xs text-muted-foreground">
                {intl.formatMessage({ id: "mcp.webhooks.sends", defaultMessage: "Sends: {events}" }, { events })}
              </p>
              <p className="mt-1 font-mono text-xs text-muted-foreground">{webhook.secret_hint}</p>
              {!webhook.is_enabled && (
                <p className="mt-1 text-xs text-block-text" data-testid="webhook-off-reason">
                  {offReason}
                  {webhook.disabled_reason === "plan" && <>{" "}<BiggerPlanLink metric="webhooks" /></>}
                </p>
              )}
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" disabled={busy || !webhook.is_enabled} onClick={() => void onTest()} data-testid="webhook-test">
                {busy && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
                {intl.formatMessage({ id: "mcp.webhooks.test", defaultMessage: "Send test" })}
              </Button>
              <Button variant="outline" size="sm" aria-expanded={showLog} onClick={() => setShowLog((open) => !open)} data-testid="webhook-log-toggle">
                {intl.formatMessage({ id: "mcp.webhooks.log", defaultMessage: "Deliveries" })}
              </Button>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => setEditing(true)} data-testid="webhook-edit">
                {intl.formatMessage({ id: "mcp.webhooks.edit", defaultMessage: "Edit" })}
              </Button>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => setConfirm("rotate")} data-testid="webhook-rotate">
                {intl.formatMessage({ id: "mcp.webhooks.rotate", defaultMessage: "Rotate secret" })}
              </Button>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => void onToggle()} data-testid="webhook-toggle">
                {webhook.is_enabled
                  ? intl.formatMessage({ id: "mcp.webhooks.turn_off", defaultMessage: "Turn off" })
                  : intl.formatMessage({ id: "mcp.webhooks.turn_on", defaultMessage: "Turn on" })}
              </Button>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => setConfirm("delete")} data-testid="webhook-delete">
                {intl.formatMessage({ id: "mcp.webhooks.delete", defaultMessage: "Delete" })}
              </Button>
            </div>
          </div>
        )}
        {showLog && <WebhookDeliveries webhookId={webhook.id} version={version} />}
      </CardContent>

      <AlertDialog open={confirm !== null} onOpenChange={(open) => !open && setConfirm(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirm === "rotate"
                ? intl.formatMessage({ id: "mcp.webhooks.rotate_title", defaultMessage: "Rotate the secret of {name}?" }, { name: webhook.name })
                : intl.formatMessage({ id: "mcp.webhooks.delete_title", defaultMessage: "Delete {name}?" }, { name: webhook.name })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirm === "rotate"
                ? intl.formatMessage({
                    id: "mcp.webhooks.rotate_body",
                    defaultMessage: "You get a new secret, shown once. Deliveries are signed with it from now on, so update your receiver.",
                  })
                : intl.formatMessage({
                    id: "mcp.webhooks.delete_body",
                    defaultMessage: "Postory stops sending to this URL, and its delivery log is deleted.",
                  })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{intl.formatMessage({ id: "mcp.keys.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
            <AlertDialogAction
              data-testid="webhook-confirm"
              onClick={() => {
                const action = confirm;
                setConfirm(null);
                void (action === "rotate" ? onRotate() : onDelete());
              }}
            >
              {confirm === "rotate"
                ? intl.formatMessage({ id: "mcp.webhooks.rotate", defaultMessage: "Rotate secret" })
                : intl.formatMessage({ id: "mcp.webhooks.delete", defaultMessage: "Delete" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}

/**
 * The edit form: the add form's fields, prefilled. Save sends only what
 * changed and is off while nothing did, the URL is empty or no event is ticked.
 */
function WebhookEditForm({
  webhook,
  available,
  busy,
  onSave,
  onCancel,
}: {
  webhook: Webhook;
  available: WebhookEventType[];
  busy: boolean;
  onSave: (change: WebhookChange) => Promise<void>;
  onCancel: () => void;
}) {
  const intl = useIntl();
  const saved: WebhookFieldValues = { url: webhook.url, name: webhook.name, events: webhook.events };
  const [value, setValue] = useState<WebhookFieldValues>(saved);
  const change = webhookChange(saved, value, available);
  const ready = Object.keys(change).length > 0 && value.url.trim() !== "" && value.events.length > 0;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (ready && !busy) await onSave(change);
  };

  return (
    <form className="flex flex-col gap-4" onSubmit={submit} data-testid="webhook-edit-form">
      <div className="flex items-center gap-2">
        <WebhookIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span className="min-w-0 truncate text-sm font-medium">{webhook.name}</span>
      </div>
      <WebhookFields
        idPrefix={`webhook-edit-${webhook.id}`}
        testIdPrefix="webhook-edit"
        available={available}
        value={value}
        disabled={busy}
        onChange={setValue}
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" size="sm" variant="accent" disabled={busy || !ready} data-testid="webhook-edit-save">
          {busy && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
          {intl.formatMessage({ id: "mcp.webhooks.save", defaultMessage: "Save" })}
        </Button>
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={onCancel} data-testid="webhook-edit-cancel">
          {intl.formatMessage({ id: "mcp.keys.cancel", defaultMessage: "Cancel" })}
        </Button>
        <p className="text-xs text-muted-foreground">
          {intl.formatMessage({ id: "mcp.webhooks.secret_kept", defaultMessage: "The secret stays the same." })}
        </p>
      </div>
    </form>
  );
}

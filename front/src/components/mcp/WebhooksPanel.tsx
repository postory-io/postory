"use client";

import { useCallback, useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { WebhookCard } from "@/components/mcp/WebhookCard";
import { WebhookCreateCard } from "@/components/mcp/WebhookCreateCard";
import type { WebhookChange } from "@/components/mcp/webhookChange";
import { WebhookSecretCard } from "@/components/mcp/WebhookSecretCard";
import { deliveryErrorLabel, refusalText } from "@/components/mcp/webhookText";
import { Button } from "@/components/ui/button";
import { isLimitError } from "@/services/apiEvents";
import {
  createWebhook,
  deleteWebhook,
  listWebhooks,
  rotateWebhookSecret,
  testWebhook,
  updateWebhook,
  type Webhook,
  type WebhookEventType,
  type WebhooksResponse,
} from "@/services/webhooks";

interface Shown {
  name: string;
  secret: string;
  rotated: boolean;
}

/**
 * Settings → Webhooks: the endpoints Postory sends signed events to
 * (`back/app/services/webhooks`). The `whsec_` secret lives only in `shown`
 * until "I've copied it" — never in the list, never refetched. How to verify
 * a request: `/docs/api/webhooks`.
 */
export function WebhooksPanel() {
  const intl = useIntl();
  const [data, setData] = useState<WebhooksResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [shown, setShown] = useState<Shown | null>(null);
  const [versions, setVersions] = useState<Record<string, number>>({});

  const load = useCallback(async () => {
    setIsLoading(true);
    try {
      setData(await listWebhooks());
      setFailed(false);
    } catch (error) {
      console.error("Could not load webhooks", error);
      setFailed(true);
    } finally {
      setIsLoading(false);
    }
  }, []);

  // Load-on-mount without a synchronous setState in the effect body (the ApiKeysPanel pattern).
  useEffect(() => {
    let active = true;
    listWebhooks()
      .then((answer) => active && setData(answer))
      .catch((error) => {
        console.error("Could not load webhooks", error);
        if (active) setFailed(true);
      })
      .finally(() => active && setIsLoading(false));
    return () => {
      active = false;
    };
  }, []);

  const replace = (webhook: Webhook) =>
    setData((current) =>
      current ? { ...current, webhooks: current.webhooks.map((row) => (row.id === webhook.id ? webhook : row)) } : current
    );

  /** One turned off or deleted leaves its place to one the plan had paused: read what runs now. */
  const rereadPaused = async () => {
    if (data?.webhooks.some((row) => row.disabled_reason === "plan")) setData(await listWebhooks());
  };

  const run = async (webhook: Webhook, action: () => Promise<void>, fallback: string) => {
    setBusyId(webhook.id);
    try {
      await action();
    } catch (error) {
      // The limit dialog is already open for a plan limit.
      if (!isLimitError(error)) toast.error(refusalText(intl, error, fallback));
    } finally {
      setBusyId(null);
    }
  };

  const handleCreate = async (input: { url: string; name?: string; events: WebhookEventType[] }) => {
    setCreating(true);
    try {
      const created = await createWebhook(input);
      setData((current) => (current ? { ...current, webhooks: [created.webhook, ...current.webhooks] } : current));
      setShown({ name: created.webhook.name, secret: created.secret, rotated: false });
      return true;
    } catch (error) {
      // The limit dialog is already open for a plan limit.
      if (!isLimitError(error)) toast.error(refusalText(intl, error, intl.formatMessage({ id: "mcp.webhooks.create_error", defaultMessage: "Could not add the webhook." })));
      return false;
    } finally {
      setCreating(false);
    }
  };

  const handleTest = (webhook: Webhook) =>
    run(webhook, async () => {
      const delivery = await testWebhook(webhook.id);
      setVersions((current) => ({ ...current, [webhook.id]: (current[webhook.id] ?? 0) + 1 }));
      if (delivery.status === "succeeded") {
        toast.success(
          intl.formatMessage(
            { id: "mcp.webhooks.test_ok", defaultMessage: "Test delivered: your endpoint answered {code}." },
            { code: delivery.last_status_code ?? 200 }
          )
        );
      } else {
        const answer = delivery.last_status_code !== null
          ? `HTTP ${delivery.last_status_code}`
          : deliveryErrorLabel(intl, delivery.last_error ?? "error");
        // A failed test can turn the endpoint off (a 410): the card reads the server's state again.
        const fresh = await listWebhooks().catch((error) => {
          console.error("Could not reload webhooks", error);
          return null;
        });
        if (fresh) setData(fresh);
        const turnedOff = fresh?.webhooks.some((row) => row.id === webhook.id && !row.is_enabled) ?? false;
        if (delivery.status === "pending") {
          toast.error(
            intl.formatMessage(
              { id: "mcp.webhooks.test_failed", defaultMessage: "Test not delivered ({answer}). It is retried like any delivery." },
              { answer }
            )
          );
        } else if (turnedOff) {
          toast.error(
            intl.formatMessage(
              { id: "mcp.webhooks.test_failed_off", defaultMessage: "Test not delivered ({answer}). The webhook was turned off." },
              { answer }
            )
          );
        } else {
          toast.error(
            intl.formatMessage(
              { id: "mcp.webhooks.test_failed_final", defaultMessage: "Test not delivered ({answer}). It won't be retried." },
              { answer }
            )
          );
        }
      }
    }, intl.formatMessage({ id: "mcp.webhooks.test_error", defaultMessage: "Could not send the test." }));

  const handleToggle = (webhook: Webhook) =>
    run(webhook, async () => {
      replace(await updateWebhook(webhook.id, { is_enabled: !webhook.is_enabled }));
      await rereadPaused();
    },
      intl.formatMessage({ id: "mcp.webhooks.update_error", defaultMessage: "Could not change the webhook." }));

  /** True once saved; a refusal is toasted and the card keeps its form open. */
  const handleEdit = async (webhook: Webhook, change: WebhookChange) => {
    let saved = false;
    await run(webhook, async () => {
      replace(await updateWebhook(webhook.id, change));
      saved = true;
      toast.success(intl.formatMessage({ id: "mcp.webhooks.saved", defaultMessage: "Webhook saved." }));
    }, intl.formatMessage({ id: "mcp.webhooks.update_error", defaultMessage: "Could not change the webhook." }));
    return saved;
  };

  const handleRotate = (webhook: Webhook) =>
    run(webhook, async () => {
      const rotated = await rotateWebhookSecret(webhook.id);
      replace(rotated.webhook);
      setShown({ name: rotated.webhook.name, secret: rotated.secret, rotated: true });
    }, intl.formatMessage({ id: "mcp.webhooks.rotate_error", defaultMessage: "Could not rotate the secret." }));

  const handleDelete = (webhook: Webhook) =>
    run(webhook, async () => {
      await deleteWebhook(webhook.id);
      setData((current) => (current ? { ...current, webhooks: current.webhooks.filter((row) => row.id !== webhook.id) } : current));
      await rereadPaused();
    }, intl.formatMessage({ id: "mcp.webhooks.delete_error", defaultMessage: "Could not delete the webhook." }));

  if (isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (failed || !data) {
    return (
      <div role="alert" className="flex items-center justify-between gap-4 rounded-2xl border border-destructive/30 p-4 text-sm">
        <span>{intl.formatMessage({ id: "mcp.webhooks.load_error", defaultMessage: "Could not load your webhooks." })}</span>
        <Button variant="outline" onClick={() => void load()}>
          {intl.formatMessage({ id: "mcp.manage.retry", defaultMessage: "Retry" })}
        </Button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6 pt-0" data-testid="webhooks-panel">
      {shown && (
        <WebhookSecretCard name={shown.name} secret={shown.secret} rotated={shown.rotated} onDone={() => setShown(null)} />
      )}
      <WebhookCreateCard
        events={data.available_events}
        busy={creating}
        disabled={data.webhooks.length >= data.max_webhooks}
        onCreate={handleCreate}
      />
      <p className="text-xs text-muted-foreground">
        {intl.formatMessage(
          {
            id: "mcp.webhooks.verify_hint",
            defaultMessage: "Each request is signed (Standard Webhooks). <link>How to verify it and what each event carries</link>.",
          },
          { link: (chunks) => <a href="/docs/api/webhooks" className="underline underline-offset-2 hover:text-spot-text">{chunks}</a> }
        )}
      </p>
      {data.webhooks.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="webhooks-empty">
          {intl.formatMessage({ id: "mcp.webhooks.empty", defaultMessage: "No webhooks yet." })}
        </p>
      ) : (
        data.webhooks.map((webhook) => (
          <WebhookCard
            key={webhook.id}
            webhook={webhook}
            available={data.available_events}
            busy={busyId === webhook.id}
            version={versions[webhook.id] ?? 0}
            onTest={() => handleTest(webhook)}
            onEdit={(change) => handleEdit(webhook, change)}
            onToggle={() => handleToggle(webhook)}
            onRotate={() => handleRotate(webhook)}
            onDelete={() => handleDelete(webhook)}
          />
        ))
      )}
    </div>
  );
}

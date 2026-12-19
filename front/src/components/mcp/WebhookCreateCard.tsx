"use client";

import { useState, type FormEvent } from "react";
import { useIntl } from "react-intl";
import { Loader2 } from "lucide-react";

import { WebhookFields } from "@/components/mcp/WebhookFields";
import { orderedEvents, type WebhookFieldValues } from "@/components/mcp/webhookChange";
import { PlanCapNote } from "@/components/billing/plans/PlanCapNote";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { WebhookEventType } from "@/services/webhooks";

/**
 * A new webhook: its https:// URL, an optional name and the events to send.
 * The event list is the server's (`available_events`), so a new event shows
 * up without a front change. "Someone replied" and "A data refresh finished" carry
 * your account data: an API key needs Read your account data for them; here,
 * signed in, every event is yours to choose.
 */
export function WebhookCreateCard({
  events,
  busy,
  disabled,
  onCreate,
}: {
  events: WebhookEventType[];
  busy: boolean;
  /** At the cap: the form says so instead of failing on submit. */
  disabled: boolean;
  onCreate: (input: { url: string; name?: string; events: WebhookEventType[] }) => Promise<boolean>;
}) {
  const intl = useIntl();
  const [value, setValue] = useState<WebhookFieldValues>({ url: "", name: "", events: ["post.published", "post.failed"] });
  const url = value.url.trim();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!url || value.events.length === 0) return;
    const ordered = orderedEvents(events, value.events);
    if (await onCreate({ url, name: value.name.trim() || undefined, events: ordered })) {
      setValue((current) => ({ ...current, url: "", name: "" }));
    }
  };

  const off = busy || disabled;

  return (
    <Card data-testid="webhook-create">
      <CardHeader>
        <CardTitle className="text-base">
          {intl.formatMessage({ id: "mcp.webhooks.create_title", defaultMessage: "Add a webhook" })}
        </CardTitle>
        <CardDescription>
          {intl.formatMessage({
            id: "mcp.webhooks.create_hint",
            defaultMessage:
              "Postory sends a signed POST to your URL when something happens — for n8n, Zapier, Make or your own server.",
          })}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="flex flex-col gap-4" onSubmit={submit}>
          <WebhookFields
            idPrefix="webhook"
            testIdPrefix="webhook"
            available={events}
            value={value}
            disabled={off}
            onChange={setValue}
          />
          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="submit"
              size="sm"
              variant="accent"
              disabled={off || !url || value.events.length === 0}
              data-testid="webhook-create-submit"
            >
              {busy && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
              {intl.formatMessage({ id: "mcp.webhooks.create", defaultMessage: "Add webhook" })}
            </Button>
            {disabled && (
              <PlanCapNote
                metric="webhooks"
                testId="webhook-cap"
                full={intl.formatMessage({
                  id: "mcp.webhooks.cap",
                  defaultMessage: "You have the most webhooks allowed. Delete one to add another.",
                })}
              />
            )}
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

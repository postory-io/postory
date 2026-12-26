"use client";

import { useIntl } from "react-intl";

import type { WebhookFieldValues } from "@/components/mcp/webhookChange";
import { eventLabel } from "@/components/mcp/webhookText";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { WebhookEventType } from "@/services/webhooks";

/**
 * A webhook's URL, optional name and events — the add form's and the edit
 * form's fields. `idPrefix` keeps element ids unique when both forms are on
 * the page; `testIdPrefix` names the test ids (`webhook` → `webhook-url`,
 * `webhook-name`, `webhook-event-<type>`). `disabled` locks the event boxes.
 */
export function WebhookFields({
  idPrefix,
  testIdPrefix,
  available,
  value,
  disabled,
  onChange,
}: {
  idPrefix: string;
  testIdPrefix: string;
  available: WebhookEventType[];
  value: WebhookFieldValues;
  disabled: boolean;
  onChange: (value: WebhookFieldValues) => void;
}) {
  const intl = useIntl();

  const toggle = (event: WebhookEventType, on: boolean) =>
    onChange({ ...value, events: on ? [...value.events, event] : value.events.filter((e) => e !== event) });

  return (
    <>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${idPrefix}-url`}>{intl.formatMessage({ id: "mcp.webhooks.url", defaultMessage: "Endpoint URL" })}</Label>
        <Input
          id={`${idPrefix}-url`}
          type="url"
          inputMode="url"
          value={value.url}
          maxLength={2000}
          onChange={(event) => onChange({ ...value, url: event.target.value })}
          placeholder="https://example.com/postory-webhook"
          data-testid={`${testIdPrefix}-url`}
          className="max-w-xl"
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${idPrefix}-name`}>{intl.formatMessage({ id: "mcp.webhooks.name", defaultMessage: "Name (optional)" })}</Label>
        <Input
          id={`${idPrefix}-name`}
          value={value.name}
          maxLength={80}
          onChange={(event) => onChange({ ...value, name: event.target.value })}
          placeholder={intl.formatMessage({ id: "mcp.webhooks.name_placeholder", defaultMessage: "e.g. n8n workflow" })}
          data-testid={`${testIdPrefix}-name`}
          className="max-w-sm"
        />
      </div>
      <fieldset className="flex min-w-0 flex-col gap-2 border-t pt-4 pointer-coarse:gap-0">
        <legend className="mb-2 text-sm font-medium">
          {intl.formatMessage({ id: "mcp.webhooks.events", defaultMessage: "Send these events" })}
        </legend>
        {available.map((event) => (
          <label key={event} className="flex items-center gap-2 text-sm pointer-coarse:min-h-11">
            <Checkbox
              checked={value.events.includes(event)}
              disabled={disabled}
              onCheckedChange={(on) => toggle(event, on === true)}
              data-testid={`${testIdPrefix}-event-${event}`}
            />
            <span>{eventLabel(intl, event)}</span>
            <code className="text-xs text-muted-foreground">{event}</code>
          </label>
        ))}
      </fieldset>
    </>
  );
}

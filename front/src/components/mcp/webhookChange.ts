import type { WebhookEventType } from "@/services/webhooks";

/** The add and edit forms' values (`WebhookFields`). */
export interface WebhookFieldValues {
  url: string;
  name: string;
  events: WebhookEventType[];
}

export type WebhookChange = Partial<WebhookFieldValues>;

/** The chosen events in the server's order (`available_events`), as the API takes them. */
export function orderedEvents(available: WebhookEventType[], chosen: WebhookEventType[]): WebhookEventType[] {
  return available.filter((event) => chosen.includes(event));
}

/** The name the server gives a webhook sent with none: its URL's host (`webhooks/endpoints._name`). */
export function defaultName(url: string): string {
  const at = url.indexOf("//");
  return (at === -1 ? url : url.slice(at + 2)).split("/")[0].slice(0, 80);
}

/**
 * What the edit form changed against the saved webhook: only those fields go
 * in the PATCH (events in the server's order). An emptied name is sent as ""
 * and the server names the webhook after its host again. A name that is
 * still the server's default (the old URL's host) follows a new URL's host:
 * left untouched, it is sent as "" too; a name the user typed never moves.
 */
export function webhookChange(
  saved: WebhookFieldValues,
  value: WebhookFieldValues,
  available: WebhookEventType[],
): WebhookChange {
  const change: WebhookChange = {};
  const url = value.url.trim();
  const name = value.name.trim();
  const events = orderedEvents(available, value.events);
  if (url !== saved.url) change.url = url;
  if (name !== saved.name) change.name = name;
  else if (change.url !== undefined && saved.name === defaultName(saved.url) && defaultName(url) !== saved.name) {
    change.name = "";
  }
  const same = events.length === saved.events.length && events.every((event) => saved.events.includes(event));
  if (!same) change.events = events;
  return change;
}

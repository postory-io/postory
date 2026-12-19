/**
 * Settings → Webhooks (`/api/webhooks`, `back/app/api/routes/webhooks.py`).
 *
 * Where Postory sends signed events (Standard Webhooks). Create and rotate are
 * the only answers that carry the `whsec_` secret, and the UI shows it once.
 * A refusal carries a `code` (`ApiError.code`): `private_address`,
 * `invalid_argument`, `conflict`, `not_found`. Snake_case kept, as served.
 */
import { apiRequest } from "./api";

export type WebhookEventType =
  | "post.published"
  | "post.failed"
  | "post.scheduled"
  | "reply.received"
  | "import.completed";

export interface Webhook {
  id: string;
  name: string;
  url: string;
  events: WebhookEventType[];
  /** `null` = every account. */
  connection_ids: string[] | null;
  is_enabled: boolean;
  /** Why it is off: `user` | `revoked` (its API key) | `gone` (answered 410) | `failing` | `plan` (past what the plan has). */
  disabled_reason: string | null;
  created_via: string;
  /** `whsec_…` and the last four characters — never the secret. */
  secret_hint: string;
  consecutive_failures: number;
  created_at: string | null;
  last_success_at: string | null;
  last_failure_at: string | null;
}

export interface WebhooksResponse {
  webhooks: Webhook[];
  available_events: WebhookEventType[];
  max_webhooks: number;
}

export interface WebhookSecret {
  webhook: Webhook;
  secret: string;
}

export interface WebhookDelivery {
  id: string;
  event_id: string;
  event_type: string;
  /** `pending` (retried at `next_attempt_at`) | `succeeded` | `failed` | `abandoned`. */
  status: "pending" | "succeeded" | "failed" | "abandoned";
  attempt: number;
  last_status_code: number | null;
  /** No status code: `timeout`, `connect`, `private_address`, `unsafe_url`, `http_error`, `error`. */
  last_error: string | null;
  response_ms: number | null;
  next_attempt_at: string | null;
  created_at: string | null;
  delivered_at: string | null;
}

export interface WebhookDeliveries {
  webhook_id: string;
  deliveries: WebhookDelivery[];
}

// Suffixes are written at the call (`${path(id)}/test`), so the OpenAPI lock
// (`openapi.integration.test.ts`) reads each route whole.
const path = (id: string) => `/api/webhooks/${encodeURIComponent(id)}`;

export async function listWebhooks(): Promise<WebhooksResponse> {
  return apiRequest<WebhooksResponse>("/api/webhooks", { method: "GET" });
}

export async function createWebhook(input: { url: string; events: WebhookEventType[]; name?: string }): Promise<WebhookSecret> {
  return apiRequest<WebhookSecret>("/api/webhooks", { method: "POST", body: input, retryIdempotent: false });
}

export async function updateWebhook(
  id: string,
  change: Partial<{ url: string; events: WebhookEventType[]; name: string; is_enabled: boolean }>,
): Promise<Webhook> {
  return apiRequest<Webhook>(path(id), { method: "PATCH", body: change });
}

export async function deleteWebhook(id: string): Promise<void> {
  await apiRequest(path(id), { method: "DELETE" });
}

/** A new secret, used from the next delivery on; the old one stops at once. */
export async function rotateWebhookSecret(id: string): Promise<WebhookSecret> {
  return apiRequest<WebhookSecret>(`${path(id)}/rotate-secret`, { method: "POST", retryIdempotent: false });
}

/** Sends a signed `webhook.test` now and answers how the endpoint replied. */
export async function testWebhook(id: string): Promise<WebhookDelivery> {
  return apiRequest<WebhookDelivery>(`${path(id)}/test`, { method: "POST", retryIdempotent: false });
}

export async function listWebhookDeliveries(id: string, limit = 50): Promise<WebhookDeliveries> {
  return apiRequest<WebhookDeliveries>(`${path(id)}/deliveries?limit=${limit}`, { method: "GET" });
}

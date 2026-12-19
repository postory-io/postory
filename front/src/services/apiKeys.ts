/**
 * Settings → API keys (`/api/api-keys`, `back/app/api/routes/api_keys.py`).
 *
 * A key is a grant (`services/api_keys.py`): scopes, pause and revoke work as
 * for a connected AI app. Create and rotate are the only answers that carry the
 * plaintext key, and the UI shows it once. Generated types, snake_case kept.
 */
import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";

export type ApiKey = components["schemas"]["ApiKeyResponse"];
export type ApiKeysResponse = components["schemas"]["ApiKeysResponse"];
export type ApiKeySecret = components["schemas"]["ApiKeySecretResponse"];

export async function listApiKeys(): Promise<ApiKeysResponse> {
  return apiRequest<ApiKeysResponse>("/api/api-keys", { method: "GET" });
}

/** `scopes`: the optional rows ticked; "Postory drafts" is always added. A `copy_key` links one's own copy and takes none. */
export async function createApiKey(name: string, scopes: string[], kind: "api_key" | "copy_key" = "api_key"): Promise<ApiKeySecret> {
  return apiRequest<ApiKeySecret>("/api/api-keys", {
    method: "POST",
    body: kind === "api_key" ? { name, scopes } : { name, scopes, kind },
    retryIdempotent: false,
  });
}

/** A new secret for the same key; the old one keeps working for 24 hours. */
export async function rotateApiKey(keyId: string): Promise<ApiKeySecret> {
  return apiRequest<ApiKeySecret>(`/api/api-keys/${encodeURIComponent(keyId)}/rotate`, {
    method: "POST",
    retryIdempotent: false,
  });
}

/** Change what a key may do; the key stays. `scopes`: the optional rows ticked. */
export async function updateApiKeyScopes(keyId: string, scopes: string[]): Promise<ApiKey> {
  return apiRequest<ApiKey>(`/api/api-keys/${encodeURIComponent(keyId)}`, {
    method: "PATCH",
    body: { scopes },
  });
}

/** Revoke: refused from its next call; posts it queued are cancelled. */
export async function revokeApiKey(keyId: string): Promise<ApiKey> {
  return apiRequest<ApiKey>(`/api/api-keys/${encodeURIComponent(keyId)}`, {
    method: "DELETE",
  });
}

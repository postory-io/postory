/**
 * The local subscriptions of a development install: their account state, the app's sign-in and logout, over
 * `back/app/api/routes/local_ai.py` (`/api/local-ai/*`, 404 in production).
 */
import { apiRequest } from "./api"
import type { components } from "@/types/api.generated"

export type SubscriptionAccount = components["schemas"]["LocalSubscriptionAccount"]
export type SubscriptionSignIn = components["schemas"]["LocalSignIn"]

const BASE = "/api/local-ai/subscriptions"
const loginPath = (provider: string) => `${BASE}/${encodeURIComponent(provider)}/login`

/** Each enabled subscription's state and account. */
export async function getSubscriptionAccounts(): Promise<SubscriptionAccount[]> {
  return (await apiRequest<components["schemas"]["LocalSubscriptionAccounts"]>(BASE, { method: "GET" })).accounts
}

export function startSignIn(provider: string): Promise<SubscriptionSignIn> {
  return apiRequest(loginPath(provider), { method: "POST" })
}

export function getSignIn(provider: string): Promise<SubscriptionSignIn> {
  return apiRequest(loginPath(provider), { method: "GET" })
}

/** Stops the sign-in under way; the login there was before it stays. */
export function cancelSignIn(provider: string): Promise<SubscriptionSignIn> {
  return apiRequest(loginPath(provider), { method: "DELETE" })
}

/** Signs this install out of the subscription: `idle` once it reads logged out, else `failed`. */
export function logOutSubscription(provider: string): Promise<SubscriptionSignIn> {
  return apiRequest(`${BASE}/${encodeURIComponent(provider)}/logout`, { method: "POST" })
}

/** The code the provider's page gave (Claude, Gemini). */
export function sendSignInCode(provider: string, code: string): Promise<SubscriptionSignIn> {
  return apiRequest(`${loginPath(provider)}/code`, { method: "POST", body: { code } })
}

/** One model an Ollama server has (`back/app/schemas/local_ai.py` `OllamaModel`). */
export interface OllamaModel {
  name: string
  size: number | null
  family: string | null
  parameters: string | null
  capabilities: string[]
  /** Whether it can call tools (the Postory Agent needs them); null where the server does not say. */
  tools: boolean | null
  vision: boolean
  context_length: number | null
  /** Its name is short enough to be a model id everywhere. */
  fits: boolean
}

/** The owner's Ollama server as saved (`OllamaSettings`). */
export interface OllamaSettings {
  base_url: string
  /** The server's environment holds a key for this address (`OLLAMA_API_KEY`); the database never does. */
  has_key: boolean
  models: string[]
  /** Turned-on models the server no longer has. */
  missing: string[]
  state: "ready" | "logged_out" | "unavailable" | null
  default_base_url: string
}

const OLLAMA = "/api/local-ai/ollama"

export function getOllamaSettings(): Promise<OllamaSettings> {
  return apiRequest(OLLAMA, { method: "GET" })
}

/** The models the server at `baseUrl` has, read before it is saved. */
export async function listOllamaModels(baseUrl: string): Promise<OllamaModel[]> {
  return (await apiRequest<{ models: OllamaModel[] }>(`${OLLAMA}/models`, { method: "POST", body: { base_url: baseUrl } })).models
}

export function saveOllamaSettings(baseUrl: string, models: string[]): Promise<OllamaSettings> {
  return apiRequest(OLLAMA, { method: "PUT", body: { base_url: baseUrl, models } })
}

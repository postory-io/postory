/**
 * Settings → Connectors: the user's tool connections, over
 * `back/app/api/routes/tool_connectors.py` (`/api/tool-connectors/*`). The word
 * "connectors" alone means social channels in this app (`services/connectors.ts`); these
 * are the outside services the Postory Agent reads over MCP (Notion, Canva, a custom URL).
 *
 * No answer here carries a token or a key: the response models have no field for one.
 */
import { apiRequest } from "./api"
import type { components } from "@/types/api.generated"

export type ToolConnection = components["schemas"]["ToolConnectorConnectionView"]
export type ToolConnectorTool = components["schemas"]["ToolConnectorToolView"]
export type ToolConnectorCatalogEntry = components["schemas"]["ToolConnectorCatalogEntryView"]
export type ToolConnectorActivityItem = components["schemas"]["ToolConnectorActivityItem"]
export type ToolConnectorActivity = components["schemas"]["ToolConnectorActivityResponse"]
export type ToolConnectorStart = components["schemas"]["ToolConnectorStartConnectionResponse"]
export type ToolConnectorPolicy = NonNullable<ToolConnectorTool["policy"]>
export type ToolConnectionStatus = ToolConnection["status"]
/** One connection with each tool's input schema and annotations, and the review's changed fields (JSON text, cut at 8 KB). */
export type ToolConnectionDetail = components["schemas"]["ToolConnectorConnectionDetail"]
export type ToolConnectorToolDetail = components["schemas"]["ToolConnectorToolDetail"]
export type ToolConnectorFieldChange = components["schemas"]["ToolConnectorFieldChange"]

const BASE = "/api/tool-connectors"

/** The one-click connectors, each with the user's connection to it, if any. */
export async function listToolConnectorCatalog(): Promise<ToolConnectorCatalogEntry[]> {
  return (await apiRequest<components["schemas"]["ToolConnectorCatalogResponse"]>(`${BASE}/catalog`, { method: "GET" })).entries
}

/** The user's connections with their approved tools and policies, and the cap. */
export async function listToolConnections(): Promise<components["schemas"]["ToolConnectorConnectionsResponse"]> {
  return apiRequest(`${BASE}/connections`, { method: "GET" })
}

/** One connection in full: the list's light view plus each tool's schema and annotations and the review's changes.
 *  The list, a PATCH, refresh-tools and approve-snapshot answer the light view: read this again after them. */
export async function getToolConnection(id: string): Promise<ToolConnectionDetail> {
  return apiRequest(`${BASE}/connections/${id}`, { method: "GET" })
}

/** A custom server: its HTTPS URL, a name, and an API key or bearer token if it takes one. */
export interface CustomToolConnector {
  name?: string
  url: string
  apiKey?: string
}

/**
 * Start a connect: a catalog `slug` (with the key of one whose `auth` is `api_key`), or a custom server. `authorize` answers the URL to
 * open in this tab (the provider comes back to `/settings/connectors/callback`); a key or
 * a server with no sign-in answers `connected` at once.
 */
export async function startToolConnection(target: { slug: string; apiKey?: string } | { custom: CustomToolConnector }): Promise<ToolConnectorStart> {
  const body = "slug" in target
    ? { slug: target.slug, ...(target.apiKey ? { api_key: target.apiKey } : {}) }
    : { custom: { url: target.custom.url, ...(target.custom.name ? { name: target.custom.name } : {}), ...(target.custom.apiKey ? { api_key: target.custom.apiKey } : {}) } }
  return apiRequest(`${BASE}/connections/start`, { method: "POST", body, retryIdempotent: false })
}

/** Finish an OAuth connect with what the provider sent to the callback page. */
export async function completeToolConnectorOAuth(data: { code: string; state: string; iss?: string | null }): Promise<ToolConnection> {
  return apiRequest(`${BASE}/oauth/complete`, {
    method: "POST",
    body: { code: data.code, state: data.state, ...(data.iss ? { iss: data.iss } : {}) },
    retryIdempotent: false,
  })
}

/** Turn a connection on or off, or set the named tools' policies. */
export async function updateToolConnection(
  id: string, data: { enabled?: boolean; policies?: Record<string, ToolConnectorPolicy> },
): Promise<ToolConnection> {
  return apiRequest(`${BASE}/connections/${id}`, { method: "PATCH", body: data })
}

/** Approve the changed tool list under review: it becomes what the agent may use. */
export async function approveToolConnectorSnapshot(id: string): Promise<ToolConnection> {
  return apiRequest(`${BASE}/connections/${id}/approve-snapshot`, { method: "POST", retryIdempotent: false })
}

/** List the server's tools again; a change waits for review. */
export async function refreshToolConnectorTools(id: string): Promise<ToolConnection> {
  return apiRequest(`${BASE}/connections/${id}/refresh-tools`, { method: "POST", retryIdempotent: false })
}

/** Revoke at the server where it can, then delete the connection and its tokens. */
export async function disconnectToolConnection(id: string): Promise<void> {
  await apiRequest<void>(`${BASE}/connections/${id}`, { method: "DELETE" })
}

/** The user's connector calls and events, newest first. */
export async function listToolConnectorActivity(offset = 0, limit = 50): Promise<ToolConnectorActivity> {
  return apiRequest(`${BASE}/activity?limit=${limit}&offset=${offset}`, { method: "GET" })
}

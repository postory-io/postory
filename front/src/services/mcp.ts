/**
 * MCP management: the connected AI apps (`/api/mcp/grants`).
 *
 * Generated types, snake_case kept as the backend sends it (the default for new
 * domains — see the frontend standards' API layer section).
 *
 * A grant is the server's record of what one connector may do, so nothing here
 * caches a scope list locally: every mutation answers with the row as stored,
 * and the page renders that rather than what it hoped it wrote.
 */
import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";

export type McpGrant = components["schemas"]["McpGrantResponse"];
export type McpGrantsResponse = components["schemas"]["McpGrantsResponse"];

/**
 * The scopes a grant can hold (`back/app/mcp/scopes.py` is the vocabulary). The
 * server sends its own list in `available_scopes`.
 *
 * Read + drafts are the always-on "Postory drafts" row; publish, data and
 * import are the three a user may switch off. Import needs data (the backend
 * drops it otherwise — `scopes.PREREQUISITES`). How they render:
 * `components/mcp/permissions`.
 */
export const MCP_SCOPE_DRAFTS = "postory:drafts";
export const MCP_SCOPE_PUBLISH = "postory:publish";
export const MCP_SCOPE_DATA = "postory:data";
export const MCP_SCOPE_IMPORT = "postory:import";

export async function listGrants(): Promise<McpGrantsResponse> {
  return apiRequest<McpGrantsResponse>("/api/mcp/grants", { method: "GET" });
}

export async function updateGrantScopes(
  grantId: string,
  scopes: string[]
): Promise<McpGrant> {
  return apiRequest<McpGrant>(`/api/mcp/grants/${encodeURIComponent(grantId)}`, {
    method: "PATCH",
    body: { scopes },
  });
}

export async function revokeGrant(grantId: string): Promise<McpGrant> {
  return apiRequest<McpGrant>(`/api/mcp/grants/${encodeURIComponent(grantId)}`, {
    method: "DELETE",
  });
}

/**
 * Pause or resume ONE app, between the account-wide switch and disconnecting:
 * the grant keeps its scopes and its tokens, every tool call is refused while
 * `paused_at` is set, and a delivery it had queued is skipped when its time
 * comes (`services/mcp_grant_pause.py`). Answers with the stored row, so the
 * card re-renders from what the server holds rather than from the guess.
 */
export async function setGrantPaused(
  grantId: string,
  paused: boolean
): Promise<McpGrant> {
  return apiRequest<McpGrant>(
    `/api/mcp/grants/${encodeURIComponent(grantId)}/pause`,
    { method: "PATCH", body: { paused } }
  );
}

export type McpPruneOlderResponse = components["schemas"]["PruneOlderResponse"];

/**
 * Disconnect one app's older connections — superseded by a newer one of the
 * same app and idle 30 days (`services/mcp_grant_groups.py`). The server
 * re-reads the rule under row locks, so a connection used since the page
 * loaded stays. `group` is the list's group key (`aiAppFamilies.groupKey`).
 * Answers with the fresh list plus how many it disconnected.
 */
export async function pruneOlderGrants(group: string): Promise<McpPruneOlderResponse> {
  return apiRequest<McpPruneOlderResponse>("/api/mcp/grants/prune", {
    method: "POST",
    body: { group },
  });
}

export type McpPendingApproval = components["schemas"]["McpPendingApproval"];
export type McpPendingApprovals =
  components["schemas"]["McpPendingApprovalsResponse"];

/**
 * What is waiting on the signed-in owner right now — the browser-approval
 * proposals an AI app has minted and nobody has decided yet.
 *
 * Deliberately not a preview: the payload carries no post text (see
 * `services/publish/approval_notify.describe`), so the banner can say what is
 * waiting without putting the content of a post on a page the user did not ask
 * it to be on. The approval screen is where the content is shown.
 */
export async function listPendingApprovals(): Promise<McpPendingApprovals> {
  return apiRequest<McpPendingApprovals>("/api/mcp/approvals", {
    method: "GET",
  });
}

/**
 * "Pause AI access": while on, every connected app is refused on every tool,
 * reads included; nothing is disconnected. Returns the stored state.
 */
export async function setAccessPaused(paused: boolean): Promise<boolean> {
  const response = await apiRequest<
    components["schemas"]["PauseAccessResponse"]
  >("/api/mcp/grants/access", { method: "PATCH", body: { paused } });
  return response.access_paused;
}

/**
 * "Manually approve publishing in Postory". Off by default: an AI app asks in
 * its chat. On: every immediate publish and reply batch waits for the Postory
 * approval page; a schedule never does. Returns the stored state.
 */
export async function setRequireBrowserApproval(
  required: boolean
): Promise<boolean> {
  const response = await apiRequest<
    components["schemas"]["BrowserApprovalResponse"]
  >("/api/mcp/grants/approval", {
    method: "PATCH",
    body: { require_browser_approval: required },
  });
  return response.require_browser_approval;
}

export type McpActivity = components["schemas"]["McpActivityResponse"];
export type McpActivityEvent = components["schemas"]["McpActivityEvent"];

export async function listMcpActivity(filters: {
  client_id?: string; status?: string; tool?: string; before?: string;
} = {}): Promise<McpActivity> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
  return apiRequest<McpActivity>(`/api/mcp/grants/activity?${params}`, { method: "GET" });
}

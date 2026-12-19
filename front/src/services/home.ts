import { apiRequest } from "@/services/api";
import type { components } from "@/types/api.generated";
import type { HomeAttentionRead } from "@/types/home";

type BackendHomeAttention = components["schemas"]["HomeAttentionRead"];

const RECONNECT_REASONS = ["reauth", "expired", "revoked", "refresh_failed"] as const;
type ReconnectReason = (typeof RECONNECT_REASONS)[number];

function reconnectReason(raw: string | null | undefined): ReconnectReason | null {
  return (RECONNECT_REASONS as readonly string[]).includes(raw ?? "") ? (raw as ReconnectReason) : null;
}

/**
 * The start page's "needs attention" strip: the attention keys and counts, the
 * roster's reconnect and import state, failed replies. Answers 401
 * `email_not_verified` for an unverified user.
 */
export async function getHomeAttention(): Promise<HomeAttentionRead> {
  const res = await apiRequest<BackendHomeAttention>("/api/home/attention", { method: "GET" });
  return {
    accounts: (res.accounts ?? []).map((a) => ({
      connectionId: a.connection_id,
      platform: a.platform,
      handle: a.handle ?? null,
      displayName: a.display_name ?? null,
      avatarUrl: a.avatar_url ?? null,
      needsReconnect: a.needs_reconnect,
      reconnectReason: reconnectReason(a.reconnect_reason),
      suspended: a.suspended,
      processingStatus: a.processing_status ?? null,
      authVariant: a.auth_variant ?? null,
    })),
    scopeConnectionId: res.scope_connection_id ?? null,
    attention: (res.attention ?? []).map((item) => ({ key: item.key, count: item.count })),
    failedReplies: (res.failed_replies ?? []).map((f) => ({
      connectionId: f.connection_id,
      handle: f.handle ?? null,
      platform: f.platform,
      count: f.count,
    })),
    staleStyles: (res.stale_styles ?? []).map((s) => ({
      connectionId: s.connection_id,
      handle: s.handle ?? null,
      platform: s.platform,
      refreshedAt: s.refreshed_at,
    })),
    unansweredComments: (res.unanswered_comments ?? []).map((u) => ({ connectionId: u.connection_id, count: u.count })),
  };
}

/**
 * The start page's "Get Postory ready" card: which steps are done, each read
 * from real rows. Answers 401 `email_not_verified` for an unverified user.
 */
export async function getHomeSetup(): Promise<components["schemas"]["HomeSetupRead"]> {
  return apiRequest<components["schemas"]["HomeSetupRead"]>("/api/home/setup", { method: "GET" });
}

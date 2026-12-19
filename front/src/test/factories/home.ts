/**
 * Start page attention strip (`/api/home/attention`) builders, in the
 * camelCase model the strip reads. Every builder takes overrides; defaults are
 * a healthy, quiet X account with nothing flagged.
 */
import type { HomeAttentionAccount, HomeAttentionRead } from "@/types/home";

export function homeAccount(over: Partial<HomeAttentionAccount> = {}): HomeAttentionAccount {
  return {
    connectionId: "x1",
    platform: "x",
    handle: "tester",
    displayName: null,
    avatarUrl: null,
    needsReconnect: false,
    reconnectReason: null,
    suspended: false,
    processingStatus: "completed",
    ...over,
  };
}

export function homeAttention(over: Partial<HomeAttentionRead> = {}): HomeAttentionRead {
  return {
    accounts: [homeAccount()],
    scopeConnectionId: null,
    attention: [],
    failedReplies: [],
    staleStyles: [],
    unansweredComments: [],
    ...over,
  };
}

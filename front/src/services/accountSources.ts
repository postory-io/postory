/**
 * `ChatMessage.account_sources` from the session payload: the account data a Studio
 * reply read, for the quiet "Your numbers" chip (`components/chat/cards/AccountSourceChip`).
 * The API names what was read — an account, a kind, a span, a count — never the
 * data itself. The session transform (`sessions.ts`) maps them here.
 */
import type { AccountSourceRef } from "@/types/session";

export interface BackendAccountSource {
  account_id: string;
  platform?: string | null;
  username?: string | null;
  kind: AccountSourceRef["kind"];
  days?: number | null;
  since?: string | null;
  until?: string | null;
  count?: number | null;
  refreshed_at?: string | null;
}

const KINDS: readonly AccountSourceRef["kind"][] = ["performance", "top_posts", "received_replies"];

/** API refs → chip sources; an unknown kind (a newer server) is dropped, not guessed. */
export function transformAccountSources(raw: BackendAccountSource[] | null | undefined): AccountSourceRef[] | undefined {
  if (!raw || raw.length === 0) return undefined;
  const sources = raw
    .filter((s) => KINDS.includes(s.kind) && !!s.account_id)
    .map((s) => ({
      accountId: s.account_id,
      platform: s.platform ?? null,
      username: s.username ?? null,
      kind: s.kind,
      days: s.days ?? 0,
      ...(s.since && s.until ? { since: s.since, until: s.until } : {}),
      ...(typeof s.count === "number" ? { count: s.count } : {}),
      ...(s.refreshed_at ? { refreshedAt: s.refreshed_at } : {}),
    }));
  return sources.length > 0 ? sources : undefined;
}

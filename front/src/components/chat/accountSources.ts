/**
 * The accounts the quiet "Your numbers" chip (`cards/AccountSourceChip`) draws for
 * the account data a Studio reply read. The API mapping is `services/accountSources.ts`.
 */
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import type { AccountSourceRef } from "@/types/session";

/** The accounts the chip draws, from the sources themselves (one per account). */
export function sourceAccounts(sources: AccountSourceRef[]): StudioAccountRef[] {
  const seen = new Map<string, StudioAccountRef>();
  for (const source of sources) {
    if (seen.has(source.accountId)) continue;
    seen.set(source.accountId, {
      id: source.accountId,
      platform: source.platform ?? "",
      platform_username: source.username,
      platform_display_name: null,
      platform_avatar_url: null,
    });
  }
  return [...seen.values()];
}

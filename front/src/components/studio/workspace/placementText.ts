import type { IntlShape } from "react-intl";

import { dataPlatformName } from "@/lib/accountDataPlatforms";

import { accountHandle, type StudioAccountRef } from "./types";

/** "Tue 9:30" — the weekday and clock of a slot, in the reader's locale. */
export function formatSlotTime(at: string, intl: IntlShape): string {
  const date = new Date(at);
  const weekday = intl.formatDate(date, { weekday: "short" });
  const clock = intl.formatTime(date, { hour: "numeric", minute: "2-digit", hour12: intl.locale.startsWith("en") });
  return `${weekday} ${clock}`;
}

/**
 * "Tue 9:30 · X, Bluesky" — when and where; accounts whose own times differ (one
 * moved apart) read per time: "X Tue 9:30 · Bluesky Wed 10:00".
 */
export function placementWhen(
  at: string | null,
  accountIds: string[],
  times: { connectionId: string; at: string }[] | undefined,
  accounts: StudioAccountRef[],
  intl: IntlShape,
): string[] {
  const groups = new Map<string, string[]>();
  for (const t of times ?? []) {
    const key = formatSlotTime(t.at, intl);
    groups.set(key, [...(groups.get(key) ?? []), t.connectionId]);
  }
  if (groups.size > 1) {
    return [...groups].map(([time, ids]) => `${placementNetworks(ids, accounts)} ${time}`);
  }
  return [at ? formatSlotTime(at, intl) : null, placementNetworks(accountIds, accounts) || null]
    .filter((piece): piece is string => !!piece);
}

/**
 * "X, Bluesky" — the networks a placement goes to, in the accounts' own order (a
 * reschedule never flips "X, Bluesky, Threads" to "Threads, Bluesky, X"). Two
 * accounts on one network are told apart by handle ("@ana, @ana_news").
 */
export function placementNetworks(accountIds: string[], accounts: StudioAccountRef[]): string {
  const wanted = new Set(accountIds);
  const placed = accounts.filter((account) => wanted.has(account.id));
  const perPlatform = new Map<string, number>();
  for (const account of placed) perPlatform.set(account.platform, (perPlatform.get(account.platform) ?? 0) + 1);
  return placed
    .map((account) => ((perPlatform.get(account.platform) ?? 0) > 1 ? accountHandle(account) : dataPlatformName(account.platform)))
    .join(", ");
}

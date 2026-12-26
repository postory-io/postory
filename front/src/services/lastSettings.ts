import { keyedReads } from "@/lib/keyedReads"
import { settingsSchema } from "@/lib/networkLimits"
import { getPublishPrefs } from "@/services/publishPrefs"

/**
 * What an account's owner chose the last time they published there (the
 * settings its schema marks `x-postory-remembered`: TikTok's audience and
 * interactions). A post that leaves them unset goes out with these, so the
 * composer and the chat card show them already chosen.
 */
const reads = keyedReads(async (id) => (await getPublishPrefs(id)).last_settings ?? {})

/** The network's settings an unset post takes from the account's last choice. */
export function rememberedFields(platform: string | null | undefined): string[] {
  const properties = (settingsSchema(platform)?.properties ?? {}) as Record<string, Record<string, unknown>>
  return Object.keys(properties).filter((name) => properties[name]["x-postory-remembered"] === true)
}

/** The last choices of those `accounts` whose network remembers any, by account id. */
export function useLastSettings(accounts: readonly { id: string; platform: string }[]) {
  return reads.useReads(accounts.filter((account) => rememberedFields(account.platform).length > 0).map((account) => account.id))
}

/** A delivery to these accounts was made: what it went out with is their last choice now. */
export const refreshLastSettings = reads.refresh

/** `own` (a post's settings on the account) with the last choice for each field it leaves unset. */
export function withLastChoices(
  own: Record<string, unknown>, last: Record<string, unknown> | undefined,
): Record<string, unknown> {
  const unset = Object.keys(last ?? {}).filter((name) => own[name] === undefined || own[name] === null)
  if (!last || unset.length === 0) return own
  return { ...own, ...Object.fromEntries(unset.map((name) => [name, last[name]])) }
}

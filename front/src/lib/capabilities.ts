/**
 * What each selected account's network may do, and why not:
 * the one front read of the network registry's capabilities. A network's
 * platform-wide state comes from the catalog (`GET /api/networks`), refined
 * per account by the connector's `capability_states`; the sentence a refusal
 * shows is the catalog's `capabilities_copy` — the same words the server's
 * `capability_unsupported` and MCP use, in the user's language. No component
 * names a network: LinkedIn's "no first comment" is its registry entry.
 */
import { DEFAULT_LOCALE } from "@/lib/i18n/config"
import { networkCapability, networkDescriptor, networksSnapshot } from "@/lib/networkLimits"
import { platformName } from "@/lib/platformNames"

/** The registry's capability states (a connector's `capability_states` values). */
export type CapabilityState = "available" | "needs_reconnect" | "not_available_yet" | "unsupported"

/** What the gate reads of an account: a connector fits as it is. */
type CapabilityAccount = {
  platform: string
  reply_permission?: boolean | null
  id?: string
  capability_states?: Record<string, CapabilityState> | null
}

/** The network's name inside a sentence ("LinkedIn"), as the server names it. */
export function networkName(platform: string | null | undefined): string {
  return networkDescriptor(platform)?.name ?? platformName(platform)
}

/** `name`'s state for one account: its own, else its network's; null while unknown. */
export function accountCapabilityState(account: CapabilityAccount, name: string): CapabilityState | null {
  const own = account.capability_states?.[name]
  if (own) return own
  // Older Threads connectors carried only the scope flag.
  if (account.platform === "threads" && account.reply_permission === false && ["thread", "finisher", "first_comment"].includes(name)) return "needs_reconnect"
  const network = networkDescriptor(account.platform)
  if (!network) return null
  return (network.capabilities[name] as CapabilityState | undefined) ?? "unsupported"
}

/** Whether an account takes `name` — now, or once it is reconnected (the
 *  content gates ask for that reconnect themselves). Unknown counts as taking:
 *  the server judges what the front cannot read yet. */
export function takesCapability(state: CapabilityState | null): boolean {
  return state === null || state === "available" || state === "needs_reconnect"
}

/** Why `name` is refused on `platform` in `state`, in the copy table's words;
 *  null when it is not refused or the catalog has not arrived. */
export function capabilityReason(
  name: string,
  state: CapabilityState | null,
  platform: string | null | undefined,
  locale?: string,
): string | null {
  if (!state || state === "available") return null
  const copy = networksSnapshot()?.capabilities_copy
  const lang = locale ?? DEFAULT_LOCALE
  const template = copy?.states[state]?.[lang] ?? copy?.states[state]?.en
  const words = copy?.capabilities[name]
  if (!template || !words) return null
  return template
    .replaceAll("{network}", networkName(platform))
    .replaceAll("{label}", words.label[lang] ?? words.label.en ?? name)
    .replaceAll("{noun}", words.noun[lang] ?? words.noun.en ?? name)
}

export interface CapabilityGate<A extends CapabilityAccount = CapabilityAccount> {
  /** At least one account takes it (or none is selected): the control is on. */
  allowed: boolean
  /** It is on, but some accounts will not get it (`affected`). */
  partial: boolean
  /** Why the first refusing account refuses (the tooltip, the note). */
  reason: string | null
  /** The selected accounts that will not get it. */
  affected: A[]
}

/** `name` across the selected accounts: on while any takes it, with the ones that won't. */
export function capabilityGate<A extends CapabilityAccount>(accounts: readonly A[], name: string, locale?: string): CapabilityGate<A> {
  const affected = accounts.filter((account) => !takesCapability(accountCapabilityState(account, name)))
  const allowed = affected.length < accounts.length || accounts.length === 0
  const first = affected[0]
  return {
    allowed,
    partial: allowed && affected.length > 0,
    reason: first ? capabilityReason(name, accountCapabilityState(first, name), first.platform, locale) : null,
    affected,
  }
}

/** Why a post with these accounts cannot repeat ("YouTube doesn't allow repeating posts"), from
 *  the first whose network says so; null when it can. A catalog that does not know yet never
 *  blocks: the server judges. */
export function repeatRefusal(platforms: readonly string[], locale?: string): string | null {
  const platform = platforms.find((name) => networkCapability(name, "repeat") === "unsupported")
  return platform ? capabilityReason("repeat", "unsupported", platform, locale) : null
}

/** Whether `platform`'s network offers `name` at all (platform-wide `available`;
 *  an account may still need a reconnect). */
export function networkOffers(platform: string | null | undefined, name: string): boolean {
  return networkCapability(platform, name) === "available"
}

/** Whether `platform`'s network may ever do `name` (anything but `unsupported`:
 *  an account may have it before the network does — Threads' delete for admins). */
export function networkMayOffer(platform: string | null | undefined, name: string): boolean {
  const state = networkCapability(platform, name)
  return state !== null && state !== "unsupported"
}

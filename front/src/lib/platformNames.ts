import { handlePrefix, networkCapability, networkDescriptor, networkLabel, networksSnapshot } from "@/lib/networkLimits";

/**
 * The one catalog of the social networks the app knows: each one's name, and
 * its place where accounts of several networks line up (a calendar card's
 * stacked avatars) — the key order, main networks first. The brand mark and
 * colour of every entry are `components/ui/platform-badge.tsx`, keyed by the
 * same ids and type-checked to cover them all. A new network is one entry
 * here and its mark there: no card or row branches on a platform name.
 * A platform missing here is still shown — under its raw id, with a neutral
 * badge — never a crash.
 */
export const PLATFORMS = {
  x: { name: "X", label: "X/Twitter" },
  "x-premium": { name: "X", label: "X/Twitter" },
  threads: { name: "Threads" },
  bluesky: { name: "Bluesky" },
  // Personal profiles only, so the channel is "LinkedIn Personal".
  linkedin: { name: "LinkedIn", label: "LinkedIn Personal" },
  instagram: { name: "Instagram" },
  facebook: { name: "Facebook" },
  youtube: { name: "YouTube" },
  telegram: { name: "Telegram" },
  tiktok: { name: "TikTok" },
  pinterest: { name: "Pinterest" },
  snapchat: { name: "Snapchat" },
  google_business: { name: "Google Business Profile" },
  mastodon: { name: "Mastodon" },
  discord: { name: "Discord" },
} as const satisfies Record<string, PlatformEntry>;

export type PlatformId = keyof typeof PLATFORMS;

interface PlatformEntry {
  name: string;
  /** Its name standing alone, when the bare name does not read as a network ("X"). */
  label?: string;
}

const ORDER = Object.keys(PLATFORMS);

/** Old rows still say "twitter". */
const ALIASES: Record<string, PlatformId> = { twitter: "x" };

function entry(platform: string | null | undefined): PlatformEntry | null {
  if (!platform) return null;
  const id = Object.hasOwn(ALIASES, platform) ? ALIASES[platform] : platform;
  return Object.hasOwn(PLATFORMS, id) ? PLATFORMS[id as PlatformId] : null;
}

export function isKnownPlatform(platform: string | null | undefined): platform is PlatformId {
  return !!platform && Object.hasOwn(PLATFORMS, platform);
}

/** The catalog id of a platform an old row may spell otherwise ("twitter"). */
function catalogId(platform: string | null | undefined): string | null {
  if (!platform) return null;
  return Object.hasOwn(ALIASES, platform) ? ALIASES[platform] : platform;
}

/** Whether a published copy's stats can be read: its network's `analytics`
 *  capability in the catalog (`GET /api/networks`; false until it lands). */
export function platformHasStats(platform: string | null | undefined): boolean {
  return networkCapability(catalogId(platform), "analytics") === "available";
}

/** Whether a published copy may be deleted from its network: its `delete`
 *  capability is not `unsupported` (an account may have it before its
 *  network does — Threads for admins; the dialog reads each delivery's own). */
export function platformCanDeletePublished(platform: string | null | undefined): boolean {
  const state = networkCapability(catalogId(platform), "delete");
  return state !== null && state !== "unsupported";
}

export function platformRank(platform: string | null | undefined): number {
  const id = catalogId(platform);
  const descriptor = networkDescriptor(id === "x-premium" ? "x" : id);
  if (descriptor) return descriptor.order;
  // Historical and writing-only rows follow all networks in the current catalog.
  const last = Math.max(-1, ...(networksSnapshot()?.networks.map((n) => n.order) ?? []));
  const index = ORDER.indexOf(id ?? "");
  return last + 1 + (index === -1 ? ORDER.length : index);
}

/**
 * The network's name in a sentence ("Waiting on X", "Delete from LinkedIn"):
 * its `name` in the network catalog (`GET /api/networks`, so a network only
 * the catalog knows is named right), else its entry here, else its raw id;
 * `fallback` for none. Never the channel's kind ("LinkedIn Personal"): that is
 * `channelKindName`, beside an account.
 */
export function platformName(platform: string | null | undefined, fallback = ""): string {
  if (!platform) return fallback;
  const id = Object.hasOwn(ALIASES, platform) ? ALIASES[platform] : platform;
  return networkDescriptor(id)?.name ?? entry(platform)?.name ?? platform;
}

/**
 * The kind of channel an account is, beside its handle ("@me · X",
 * "Jane · LinkedIn Personal"): the catalog's `label`, which tells a
 * personal profile from a Page of the same network.
 */
export function channelKindName(platform: string | null | undefined, fallback = ""): string {
  if (!platform) return fallback;
  const id = Object.hasOwn(ALIASES, platform) ? ALIASES[platform] : platform;
  return networkLabel(id) ?? entry(platform)?.name ?? platform;
}

/** The platform's name standing alone — a row's meta line, a glyph's label —
 *  where a bare "X" does not read as a platform.
 *  Sentences keep `platformName` ("Waiting on X"). */
export function platformLabel(platform: string | null | undefined, fallback = ""): string {
  const e = entry(platform);
  return e ? (e.label ?? e.name) : channelKindName(platform, fallback);
}

/** "@handle" — bare where the network names an account by name (its catalog
 *  `handle_prefix`: a Facebook Page, a LinkedIn member) — else the account's
 *  `name` (a Telegram chat with no public @username goes by its title), else
 *  the platform's name. A public page has no catalog: its answer carries the `prefix`. */
export function atHandle(
  handle: string | null | undefined,
  platform?: string | null,
  name?: string | null,
  prefix?: string,
): string {
  const clean = handle?.replace(/^@/, "").trim();
  if (clean) return `${prefix ?? handlePrefix(catalogId(platform))}${clean}`;
  return name?.trim() || platformName(platform);
}

/** A connected account's label: `atHandle` of its handle, name and network. */
export function accountLabel(
  account:
    | { platform_username?: string | null; platform_display_name?: string | null; platform?: string | null }
    | null
    | undefined,
): string {
  return atHandle(account?.platform_username, account?.platform, account?.platform_display_name);
}

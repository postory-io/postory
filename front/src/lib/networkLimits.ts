/**
 * The network registry on the front: what `GET /api/networks` served,
 * held once per page and read synchronously by the limit lookups the composer,
 * Studio and post cards call while rendering. The front holds no limit number of
 * its own: until the catalog arrives a lookup answers `Infinity` (no ceiling to
 * check against), and a component that renders a limit subscribes through
 * `useNetworks()` (`contexts/NetworksContext.tsx`) so it re-renders once it lands.
 * An account's own ceiling (X free 280 / Premium 25,000) rides on its connector
 * (`text_limits`); how a text is counted stays in `postLength.ts`.
 */
import type { components } from "@/types/api.generated"
import type { CloudOffer } from "@/types/cloudOffer"

export type NetworksCatalog = components["schemas"]["NetworksResponse"] & { cloud_offer?: CloudOffer | null }
export type NetworkDescriptor = components["schemas"]["NetworkDescriptor"]
export type ConnectionTextLimits = components["schemas"]["ConnectionTextLimits"]

/** No catalog yet: no ceiling to measure against. */
export const UNKNOWN_LIMIT = Number.POSITIVE_INFINITY

let catalog: NetworksCatalog | null = null
const listeners = new Set<() => void>()

export function networksSnapshot(): NetworksCatalog | null {
  return catalog
}

export function setNetworksCatalog(next: NetworksCatalog | null): void {
  catalog = next
  listeners.forEach((listener) => listener())
}

export function subscribeNetworks(listener: () => void): () => void {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export function networkDescriptor(platform: string | null | undefined): NetworkDescriptor | undefined {
  return catalog?.networks.find((network) => network.platform === platform)
}

/**
 * The per-part limit to write for on `platform` (the counter turns amber past
 * it): X's base 280, Threads 500, Bluesky 300, Instagram's caption, … An unknown
 * platform (or none) is advised X's base, the strictest we know — as the
 * backend's `post_length.account_limit`.
 */
export function baseTextLimit(platform: string | null | undefined): number {
  if (!catalog) return UNKNOWN_LIMIT
  const network = networkDescriptor(platform)
  if (network) return network.limits.base
  const writingOnly = catalog.writing_only_limits[platform ?? ""]
  if (writingOnly !== undefined) return writingOnly
  return networkDescriptor("x")?.limits.base ?? UNKNOWN_LIMIT
}

/**
 * The per-part ceiling a delivery to `platform` is refused past when the
 * account's tier is not known: X's Premium 25,000, every other network its one
 * limit. No platform (nothing targeted yet) takes the widest, X's Premium.
 */
export function hardTextLimit(platform: string | null | undefined): number {
  if (!catalog) return UNKNOWN_LIMIT
  const network = networkDescriptor(platform)
  if (network) return network.limits.premium ?? network.limits.base
  const writingOnly = catalog.writing_only_limits[platform ?? ""]
  if (writingOnly !== undefined) return writingOnly
  const x = networkDescriptor("x")
  return x ? (x.limits.premium ?? x.limits.base) : UNKNOWN_LIMIT
}

/** The most hashtags part 1 takes on `platform` (Instagram's 30 a caption); null: no cap or unknown. */
export function hashtagLimit(platform: string | null | undefined): number | null {
  return networkDescriptor(platform)?.limits.hashtags ?? null
}

/**
 * Hashtags in `text` as the backend counts them (`post_delivery_validation._HASHTAG_RE`,
 * `(?<!\w)#\w+`): a `#` not glued to a word, then word characters. No lookbehind
 * (Safari 14): the character before is matched instead.
 */
export function countHashtags(text: string): number {
  return text.match(/(?:^|[^\p{L}\p{M}\p{N}_])#[\p{L}\p{M}\p{N}_]+/gu)?.length ?? 0
}

export type NetworkPostType = components["schemas"]["NetworkPostType"]
export type ThreadMode = NetworkDescriptor["thread_mode"]

/**
 * How `platform` takes a post's later parts: `thread` (a reply chain), `comment`
 * (comments under the post), `none` (only part 1 goes out); null while unknown.
 */
export function threadMode(platform: string | null | undefined): ThreadMode | null {
  return networkDescriptor(platform)?.thread_mode ?? null
}

/**
 * Whether an account's network takes new posts: in the user's network catalog
 * (`GET /api/networks` lists a preview network only for an admin or app
 * reviewer) and not paused. Until the catalog loads, every connected account's
 * (the server refuses one it may not use).
 */
export function isPublishableNetwork(platform: string): boolean {
  if (!networksSnapshot()) return true
  const network = networkDescriptor(platform)
  return !!network && !network.paused
}

/**
 * Whether the user may see an account's network at all: in their catalog
 * (`GET /api/networks` lists a preview network only for an admin or app
 * reviewer: the server's `network_available`), paused or not. Until the
 * catalog loads, every connected account's.
 */
export function isAvailableNetwork(platform: string): boolean {
  if (!networksSnapshot()) return true
  return !!networkDescriptor(platform)
}

/**
 * How many of these accounts use an account slot: those on a network open to
 * the user. One on a closed network (a preview network after the user's access
 * ended) uses none — the server's count.
 */
export function slotUsingCount(accounts: readonly { platform: string }[]): number {
  return accounts.filter((a) => isAvailableNetwork(a.platform)).length
}

/** The network's display name from the catalog ("X", "Threads"); null for one it has not. */
export function networkLabel(platform: string | null | undefined): string | null {
  return networkDescriptor(platform)?.label ?? null
}

/**
 * What goes before an account's handle on `platform`: "@", or "" where the
 * "handle" is a name (a Facebook Page, a LinkedIn member). "@" while unknown.
 */
export function handlePrefix(platform: string | null | undefined): string {
  return networkDescriptor(platform)?.handle_prefix ?? "@"
}

/** Whether `platform` posts a first comment (and a finisher) under the post. */
export function hasFirstComment(platform: string | null | undefined): boolean {
  return networkDescriptor(platform)?.first_comment === true
}

/** One capability's state on `platform` ("available", "unsupported", …); null when unknown. */
export function networkCapability(platform: string | null | undefined, name: string): string | null {
  return networkDescriptor(platform)?.capabilities[name] ?? null
}

/** A network id when only the catalog is known, or a connected account with its own media ceiling. */
export type MediaTarget = string | { platform: string; media_item_limit?: number | null } | null | undefined

export function mediaPlatform(target: MediaTarget): string | null | undefined {
  return typeof target === "object" ? target?.platform : target
}

/** A default derived from the network total follows the account total. A narrower
 * format or media-kind restriction still applies inside that total. */
function accountMax(target: MediaTarget, maximum: number, networkTotal: number): number {
  const total = typeof target === "object" ? target?.media_item_limit : null
  if (total == null || total < 0 || total === networkTotal) return maximum
  return maximum === networkTotal && maximum > 0 ? total : Math.min(total, maximum)
}

/** The network's default post type (its first): what media it requires and takes. */
export function primaryPostType(platform: MediaTarget): NetworkPostType | null {
  return postTypes(platform)[0] ?? null
}

/** The kinds of post `platform` takes (Instagram's post, carousel, reel, story); [] when unknown. */
export function postTypes(platform: MediaTarget): NetworkPostType[] {
  const network = networkDescriptor(mediaPlatform(platform))
  if (!network) return []
  const total = typeof platform === "object" ? platform?.media_item_limit : null
  if (total == null || total < 0 || total === network.media.max_items_per_part) return network.post_types
  return network.post_types.map((type) => ({
    ...type, max_items: network.post_types.length === 1 && type.id === "post"
      ? accountMax(platform, type.max_items, network.media.max_items_per_part)
      : Math.min(total, type.max_items),
  }))
}

/**
 * What a post on `platform` with no post type chosen goes out as, by part 1's
 * `itemCount` attachments: the catalog's `auto_post_types` step it reaches (the
 * server's `effective_post_type` — Instagram's 2+ a carousel), else the
 * network's default; null when unknown.
 */
export function autoPostType(platform: MediaTarget, itemCount = 0): NetworkPostType | null {
  const steps = networkDescriptor(mediaPlatform(platform))?.auto_post_types ?? []
  const reached = steps.filter((step) => step.min_items <= itemCount)
  const id = reached[reached.length - 1]?.post_type
  return postTypes(platform).find((type) => type.id === id) ?? primaryPostType(platform)
}

/**
 * The post type `id` names on `platform`; unset (or one it lacks), what part
 * 1's `itemCount` attachments make it (`autoPostType`); null when unknown.
 */
export function postTypeFor(platform: MediaTarget, id: unknown, itemCount = 0, kind?: NetworkPostType["media_kinds"][number]): NetworkPostType | null {
  const types = postTypes(platform)
  const selected = types.find((type) => type.id === id)
  const automatic = autoPostType(platform, itemCount)
  if (selected || !kind || automatic?.media_kinds.includes(kind)) return selected ?? automatic
  return types.find((type) => type.media_kinds.includes(kind)) ?? automatic
}

/** The most items a post with no post type chosen may carry on `platform`: the widest type it can fall to (Instagram's carousel 20). */
function autoMaxItems(platform: MediaTarget): number | undefined {
  const reachable = new Set((networkDescriptor(mediaPlatform(platform))?.auto_post_types ?? []).map((step) => step.post_type))
  const maxes = postTypes(platform).filter((type) => reachable.has(type.id)).map((type) => type.max_items)
  return maxes.length > 0 ? Math.max(...maxes) : primaryPostType(platform)?.max_items
}

export type PreviewLayout = NetworkDescriptor["preview_layout"]

/**
 * How the composer previews a post on `platform`: its text first (`feed_text`)
 * or its media on top with the caption under it (`media_first`); `feed_text`
 * while unknown.
 */
export function previewLayout(platform: string | null | undefined): PreviewLayout {
  return networkDescriptor(platform)?.preview_layout ?? "feed_text"
}

export type PreviewLook = "media_first" | "feed_comments" | "thread"

/**
 * Which preview draws a post on `platform`, from the catalog alone: media on
 * top (`preview_layout` `media_first`, Instagram), text first with later parts
 * as comments (`thread_mode` `comment`, Facebook), else a thread. The composer's
 * preview and the calendar's peek both read it.
 */
export function previewLook(platform: string | null | undefined): PreviewLook {
  if (previewLayout(platform) === "media_first") return "media_first"
  return threadMode(platform) === "comment" ? "feed_comments" : "thread"
}

/** The network's media rules per part; null when unknown. */
export function mediaRules(platform: MediaTarget): NetworkDescriptor["media"] | null {
  const media = networkDescriptor(mediaPlatform(platform))?.media
  if (!media) return null
  const total = typeof platform === "object" ? platform?.media_item_limit : null
  if (total == null || total < 0 || total === media.max_items_per_part) return media
  return {
    ...media, max_items_per_part: total, max_images: accountMax(platform, media.max_images, media.max_items_per_part),
    max_gifs: Math.min(total, media.max_gifs), max_videos: Math.min(total, media.max_videos),
  }
}

/** The networks that take audio files, by name in the catalog's order ("Mastodon", "Telegram"): the server's `audio_platforms`. */
export function audioNetworkLabels(): string[] {
  return (catalog?.networks ?? []).filter((network) => (network.media.max_audios ?? 0) > 0).map((network) => network.label)
}

/** What a comment part takes where the network holds it to less than a post
 * (Facebook's one photo, no video); null: a comment takes what a post takes. */
export function commentMediaRules(platform: string | null | undefined): NonNullable<NetworkDescriptor["comment_media"]> | null {
  return networkDescriptor(platform)?.comment_media ?? null
}

/** The per-account settings JSON Schema of `platform`'s network (null when it has none). */
export function settingsSchema(platform: string | null | undefined): NetworkDescriptor["settings_schema"] | null {
  return networkDescriptor(platform)?.settings_schema ?? null
}

/** No destination's rule known yet: the composer's own cap on one part's media. */
export const DEFAULT_MEDIA_MAX = 10

/**
 * `max` held to an audio file's cap when the post holds one: the strictest
 * `max_audios` of the `platforms` that take audio (Mastodon, Telegram: 1),
 * as the library picker caps it (`libraryPickCap`). A network that takes none
 * (X) leaves `max` as it is: its own audio error says why.
 */
export function withAudioCap(max: number, platforms: readonly MediaTarget[], holdsAudio: boolean): number {
  if (!holdsAudio) return max
  const caps = platforms.map((platform) => mediaRules(platform)?.max_audios ?? 0).filter((cap) => cap > 0)
  return caps.length > 0 ? Math.min(max, ...caps) : max
}

/**
 * How many media items one part may carry on every one of `platforms` (the
 * strictest network's): each one's chosen post type's `max_items` when
 * `postTypeIds` names it (Instagram's carousel 20, its post or reel 1), else
 * the widest type an unchosen post falls to (Instagram's carousel 20: 2+ items
 * make one), else the network's `max_items_per_part` (X 4, Threads 20);
 * the composer's own 10 while none is targeted or the catalog hasn't arrived.
 */
export function mediaMaxPerPart(
  platforms: readonly MediaTarget[],
  postTypeIds: readonly unknown[] = [],
): number {
  const known = platforms
    .map((platform, index) => postTypes(platform).find((type) => type.id === postTypeIds[index])?.max_items
      ?? autoMaxItems(platform)
      ?? mediaRules(platform)?.max_items_per_part)
    .filter((max): max is number => typeof max === "number" && max >= 0)
  return known.length > 0 ? Math.min(...known) : DEFAULT_MEDIA_MAX
}

/**
 * How many media items a Studio card takes on every one of `platforms`: each
 * account's stored post type's `max_items` when `postTypeIds` names it (by
 * index: a Reel 1, a carousel 20), else its network's `max_items_per_part`
 * (Instagram 20, X 4), the strictest; the composer's own 10 while none is
 * known. With no post type stored, an Instagram post of 2–20 items goes out as
 * a carousel, so the network's cap — never its default type's 1 — is the card's.
 */
export function studioMediaMax(
  platforms: readonly MediaTarget[],
  postTypeIds: readonly unknown[] = [],
): number {
  const known = platforms
    .map((platform, index) => chosenPostType(platform, postTypeIds[index])?.max_items
      ?? mediaRules(platform)?.max_items_per_part)
    .filter((max): max is number => typeof max === "number" && max >= 0)
  return known.length > 0 ? Math.min(...known) : DEFAULT_MEDIA_MAX
}

/** `platform`'s post type `postTypeId` names, when it names one the catalog has. */
const chosenPostType = (platform: MediaTarget, postTypeId: unknown) =>
  postTypeId ? postTypes(platform).find((type) => type.id === postTypeId) : undefined

/**
 * How many videos one part takes on `platform`: the network's `max_videos`
 * (an Instagram carousel's 20, X 1), within its chosen post type's
 * `max_items` when `postTypeId` names one (a Reel 1); undefined while unknown.
 */
function videoMaxFor(platform: MediaTarget, postTypeId?: unknown): number | undefined {
  const max = mediaRules(platform)?.max_videos
  if (typeof max !== "number" || max < 0) return undefined
  const type = postTypeId ? postTypes(platform).find((t) => t.id === postTypeId) : undefined
  return type ? (type.media_kinds.includes("video") ? Math.min(max, type.max_items) : 0) : max
}

const knownMaxes = (maxes: (number | undefined)[]): number[] =>
  maxes.filter((max): max is number => typeof max === "number")

/**
 * How many videos a Studio card takes on every one of `platforms`: each
 * network's `max_videos` per part (an Instagram carousel's 20, X 1), within the
 * account's stored post type when `postTypeIds` names it (by index: a Reel 1),
 * the strictest; one while none is known.
 */
export function studioVideoMax(
  platforms: readonly MediaTarget[],
  postTypeIds: readonly unknown[] = [],
): number {
  const known = knownMaxes(platforms.map((platform, index) => videoMaxFor(platform, postTypeIds[index])))
  return known.length > 0 ? Math.min(...known) : 1
}

/**
 * How many videos the composer's uploader takes for the ticked `platforms`
 * and their chosen post types (`postTypeIds`, by index): the widest one's
 * (an Instagram carousel's 20), as each account's own check then names the
 * network that takes fewer (X: one); one while none is known.
 */
export function composerVideoMax(
  platforms: readonly MediaTarget[],
  postTypeIds: readonly unknown[] = [],
): number {
  const known = knownMaxes(platforms.map((platform, index) => videoMaxFor(platform, postTypeIds[index])))
  return known.length > 0 ? Math.max(...known) : 1
}

/**
 * How many videos a posts-list card takes on `platform`: its network's
 * `max_videos` within its stored post type's `max_items` (a carousel 20, a
 * Reel 1, X 1); one while unknown.
 */
export function postCardVideoMax(platform: MediaTarget, postTypeId?: unknown): number {
  return videoMaxFor(platform, postTypeId) ?? 1
}

/**
 * How many media items a posts-list card takes on `platform`: its stored post
 * type's `max_items` (a Reel 1, a carousel 20), else the network's
 * `max_items_per_part` as a Studio card (Instagram 20, X 4); the composer's own
 * 10 while unknown.
 */
export function postCardMediaMax(platform: MediaTarget, postTypeId?: unknown): number {
  return studioMediaMax([platform], [postTypeId])
}

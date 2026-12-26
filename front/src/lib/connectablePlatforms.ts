/**
 * The networks a user can connect, and the connect tiles that start them. A
 * leaf, so a URL marker (`?connect=`) is checked without loading every
 * network's connect config and its services.
 *
 * A network is a `PlatformId` (a connection's `platform`); a tile is a
 * `ConnectKey`: one per network, plus Instagram's second way in (Instagram
 * login beside the Facebook one — one network, two tiles).
 * `PLATFORM_CONNECT_CONFIG` is keyed by `ConnectKey` (its `Record` type-checks
 * it covers each one).
 */
// In picker order. A callback-page flow also starts in the consent drawer.
// A second login tile declares the connection it owns and its stored auth variant.
const TILES = [
  { key: "x", flow: "direct" },
  { key: "threads", flow: "drawer" },
  { key: "bluesky", flow: "direct" },
  { key: "linkedin", flow: "direct" },
  { key: "instagram", flow: "callback" },
  { key: "instagram_standalone", flow: "callback", platform: "instagram", authVariant: "instagram_login" },
  { key: "facebook", flow: "callback" },
  { key: "tiktok", flow: "drawer" },
  { key: "youtube", flow: "direct" },
  { key: "pinterest", flow: "direct" },
  { key: "snapchat", flow: "direct" },
  { key: "google_business", flow: "callback" },
  { key: "mastodon", flow: "drawer" },
  { key: "telegram", flow: "drawer" },
  { key: "discord", flow: "drawer" },
] as const satisfies readonly {
  key: string;
  flow: "direct" | "drawer" | "callback";
  platform?: string;
  authVariant?: string;
}[];

type Tile = (typeof TILES)[number];
type DefaultTile = Exclude<Tile, { platform: string }>;
export type ConnectKey = Tile["key"];
export type PlatformId = DefaultTile["key"];

export const CONNECT_KEYS = TILES.map((tile) => tile.key);
export const CONNECTABLE_PLATFORMS = TILES.filter((tile): tile is DefaultTile => !("platform" in tile)).map((tile) => tile.key);

const tilesByKey = new Map<ConnectKey, Tile>(TILES.map((tile) => [tile.key, tile]));

export function isPlatformId(value: string | null | undefined): value is PlatformId {
  return CONNECTABLE_PLATFORMS.some((id) => id === value);
}

export function isConnectKey(value: string | null | undefined): value is ConnectKey {
  return CONNECT_KEYS.some((key) => key === value);
}

export function connectKeyPlatform(key: ConnectKey): PlatformId {
  const tile = tilesByKey.get(key)!;
  return "platform" in tile ? tile.platform : tile.key;
}

export function connectKeyFor(
  platform: string | null | undefined,
  authVariant?: string | null,
): ConnectKey | null {
  if (!isPlatformId(platform)) return null;
  return TILES.find((tile) => "platform" in tile && tile.platform === platform && tile.authVariant === authVariant)?.key ?? platform;
}

export function opensConsentDrawer(key: ConnectKey): boolean {
  return tilesByKey.get(key)!.flow !== "direct";
}

export function picksOnCallbackPage(key: ConnectKey): boolean {
  return tilesByKey.get(key)!.flow === "callback";
}

/**
 * Before the user's catalog (`GET /api/networks`) arrives: the networks open to
 * everyone since before the preview gate. A preview network's tiles wait for
 * the catalog, which lists it only for an admin or an app reviewer.
 */
const PUBLIC_BEFORE_CATALOG: ReadonlySet<PlatformId> = new Set(["x", "threads", "bluesky", "linkedin"]);

/**
 * The tiles of `keys` this user may connect: those whose network is in their
 * catalog (`networks`: its `platform` ids), or, until it loads, the long-public
 * ones. Order kept.
 */
export function offeredConnectKeys<K extends ConnectKey>(
  keys: readonly K[],
  networks: readonly string[] | null | undefined,
): K[] {
  const open = (platform: PlatformId) =>
    networks ? networks.includes(platform) : PUBLIC_BEFORE_CATALOG.has(platform);
  return keys.filter((key) => open(connectKeyPlatform(key)));
}

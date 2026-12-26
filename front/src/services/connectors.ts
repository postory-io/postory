import { apiRequest } from "./api";
import type {
  AccountSettingsResponse,
  AccountSettingsUpdate,
  VoiceRefreshResponse,
  ConnectorDetailResponse,
  ConnectorResponse,
  ConnectorsListResponse,
  LinkedInAuthUrlResponse,
  ThreadsAuthUrlResponse,
  XAuthUrlResponse,
  XPublishResponse,
} from "@/types/connector";
import { safeSessionStorage } from "@/lib/safeStorage";

export function getTikTokAuthUrl() {
  return apiRequest<{ auth_url: string }>("/api/accounts/tiktok/auth-url");
}

export async function connectTikTok(code: string, state: string, entryPoint?: string) {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/tiktok/callback", {
    method: "POST", body: { code, state, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}

// Survives the popup-blocked fallback path where the modal redirects the main
// window: the OAuth callback page reads it back so we still know which surface
// kicked off the flow.
const ENTRY_POINT_STORAGE_KEY = "postory_oauth_entry_point";
// The page a same-tab launch navigated away from (the Chrome intent on
// Android): the callback returns there instead of /welcome or /accounts.
const RETURN_PATH_STORAGE_KEY = "postory_oauth_return_path";
// A same-tab launch that has not come back yet: written by the launch, removed
// by every callback (`consumeOAuthEntryPoint`), so a page that finds it on
// return knows the user came back from the provider without an answer.
const SAME_TAB_LAUNCH_STORAGE_KEY = "postory_oauth_same_tab_launch";

export interface SameTabLaunch {
  platform: string;
  launch: string;
  startedAt: number;
  /** The surface that launched, when it is not /welcome (`x_signup`, `x_login`). */
  entryPoint?: string;
}

/**
 * Stamped now: the launch is about to leave this document. `false` when the
 * write did not land (no or blocked sessionStorage): no return can be read.
 */
export function markSameTabLaunch(platform: string, launch: string, entryPoint?: string): boolean {
  const value: SameTabLaunch = { platform, launch, startedAt: Date.now(), ...(entryPoint ? { entryPoint } : {}) };
  return safeSessionStorage.setItemChecked(SAME_TAB_LAUNCH_STORAGE_KEY, JSON.stringify(value));
}

export function clearSameTabLaunch(): void {
  safeSessionStorage.removeItem(SAME_TAB_LAUNCH_STORAGE_KEY);
}

/**
 * Read the marker without dropping it (a malformed one reads as none), for a
 * caller that only routes the visitor to the page that takes it.
 */
export function peekSameTabLaunch(
  accept?: (marker: SameTabLaunch) => boolean,
): SameTabLaunch | undefined {
  const raw = safeSessionStorage.getItem(SAME_TAB_LAUNCH_STORAGE_KEY);
  if (raw === null) return undefined;
  try {
    const value = JSON.parse(raw) as Partial<SameTabLaunch> | null;
    if (
      typeof value?.platform !== "string" ||
      typeof value.launch !== "string" ||
      typeof value.startedAt !== "number"
    ) {
      return undefined;
    }
    const marker: SameTabLaunch = { platform: value.platform, launch: value.launch, startedAt: value.startedAt };
    if (typeof value.entryPoint === "string") marker.entryPoint = value.entryPoint;
    return !accept || accept(marker) ? marker : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Single-use: read and drop the marker; a malformed one reads as none (and is
 * dropped). `accept` lets a page take only its own launch: a marker it refuses
 * stays for the page that launched it.
 */
export function takeSameTabLaunch(
  accept?: (marker: SameTabLaunch) => boolean,
): SameTabLaunch | undefined {
  const raw = safeSessionStorage.getItem(SAME_TAB_LAUNCH_STORAGE_KEY);
  if (raw === null) return undefined;
  let marker: SameTabLaunch | undefined;
  try {
    const value = JSON.parse(raw) as Partial<SameTabLaunch> | null;
    if (
      typeof value?.platform === "string" &&
      typeof value.launch === "string" &&
      typeof value.startedAt === "number"
    ) {
      marker = { platform: value.platform, launch: value.launch, startedAt: value.startedAt };
      if (typeof value.entryPoint === "string") marker.entryPoint = value.entryPoint;
    }
  } catch {
    // fall through
  }
  if (marker && accept && !accept(marker)) return undefined;
  clearSameTabLaunch();
  return marker;
}

/**
 * Record who started this OAuth attempt. `returnPath` only for a launch that
 * navigates this tab away; every other launch clears it, so an abandoned
 * same-tab attempt can never redirect a later popup's callback.
 */
export function setOAuthEntryPoint(value: string | undefined, returnPath?: string): void {
  if (typeof window === "undefined") return;
  try {
    if (value) safeSessionStorage.setItem(ENTRY_POINT_STORAGE_KEY, value);
    else safeSessionStorage.removeItem(ENTRY_POINT_STORAGE_KEY);
    const safe = safeOAuthReturnPath(returnPath);
    if (safe) safeSessionStorage.setItem(RETURN_PATH_STORAGE_KEY, safe);
    else safeSessionStorage.removeItem(RETURN_PATH_STORAGE_KEY);
  } catch {
    // sessionStorage can throw in private/locked-down browsers — ignore.
  }
}

/**
 * A path the callback may `router.replace` to: same-origin and relative — one
 * leading `/`, never `//host` or `/\host` (both protocol-relative to a browser),
 * no backslash or control character, no scheme. Anything else is `undefined`.
 */
export function safeOAuthReturnPath(value: unknown): string | undefined {
  if (typeof value !== "string" || value.length > 2048) return undefined;
  if (!/^\/(?![/\\])/.test(value)) return undefined;
  if (/[\\\u0000-\u001f\u007f]/.test(value)) return undefined;
  if (typeof window !== "undefined") {
    try {
      if (new URL(value, window.location.origin).origin !== window.location.origin) return undefined;
    } catch {
      return undefined;
    }
  }
  return value;
}

/** Single-use: read, drop, and re-validate the stored return path. */
export function consumeOAuthReturnPath(): string | undefined {
  if (typeof window === "undefined") return undefined;
  try {
    const value = safeSessionStorage.getItem(RETURN_PATH_STORAGE_KEY);
    safeSessionStorage.removeItem(RETURN_PATH_STORAGE_KEY);
    return safeOAuthReturnPath(value);
  } catch {
    return undefined;
  }
}

export function consumeOAuthEntryPoint(): string | undefined {
  if (typeof window === "undefined") return undefined;
  // The attempt answered (success, denial or error): it is not a stall.
  clearSameTabLaunch();
  try {
    const value = safeSessionStorage.getItem(ENTRY_POINT_STORAGE_KEY) ?? undefined;
    safeSessionStorage.removeItem(ENTRY_POINT_STORAGE_KEY);
    return value;
  } catch {
    return undefined;
  }
}

// The connect tile an attempt started from (Instagram's two ways are one
// network): a callback page that offers the same way again reads it back.
const CONNECT_WAY_STORAGE_KEY = "postory_oauth_connect_way";

export function setOAuthConnectWay(key: string): void {
  safeSessionStorage.setItem(CONNECT_WAY_STORAGE_KEY, key);
}

/** Single-use: read and drop the tile the attempt started from. */
export function consumeOAuthConnectWay(): string | undefined {
  const value = safeSessionStorage.getItem(CONNECT_WAY_STORAGE_KEY) ?? undefined;
  safeSessionStorage.removeItem(CONNECT_WAY_STORAGE_KEY);
  return value;
}

/**
 * Window event: an account was connected, reconnected or disconnected in this tab; every list held open (the
 * composer's, the header's "needs attention" chip) reads them again. Each service call that does one sends it
 * itself, so no screen has to remember to.
 */
export const CONNECTORS_CHANGED_EVENT = "postory:connectors-changed"

export function notifyConnectorsChanged(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(CONNECTORS_CHANGED_EVENT))
}

/**
 * The user's channels. One paused past the plan's channels is left out
 * unless `includePaused`: Settings → Channels, which shows
 * it paused, and the calendar, whose held posts on it still need its name.
 */
export async function listConnectors({ includePaused = false }: { includePaused?: boolean } = {}): Promise<ConnectorsListResponse> {
  return apiRequest<ConnectorsListResponse>(includePaused ? "/api/accounts?include_paused=true" : "/api/accounts", {
    method: "GET",
  });
}

export async function getThreadsAuthUrl(): Promise<ThreadsAuthUrlResponse> {
  return apiRequest<ThreadsAuthUrlResponse>(
    "/api/accounts/threads/auth-url",
    { method: "GET" }
  );
}

/**
 * `state` binds the callback to the user who started the flow (single-use,
 * owner-bound, like X). The server refuses a callback without it.
 */
export async function connectThreads(
  code: string,
  state?: string | null,
  entryPoint?: string
): Promise<ConnectorResponse> {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/threads/callback", {
    method: "POST",
    body: { code, state: state || undefined, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}

export async function disconnectConnection(connectionId: string): Promise<void> {
  await apiRequest<void>(`/api/accounts/${connectionId}`, {
    method: "DELETE",
  });
  notifyConnectorsChanged();
}

export async function retryAnalysis(connectionId: string): Promise<ConnectorResponse> {
  return apiRequest<ConnectorResponse>(
    "/api/accounts/threads/retry-analysis",
    { method: "POST", body: { connection_id: connectionId } }
  );
}

export async function getConnectorDetail(
  connectionId: string
): Promise<ConnectorDetailResponse> {
  return apiRequest<ConnectorDetailResponse>(
    `/api/accounts/${connectionId}/detail`,
    { method: "GET" }
  );
}

export async function getXAuthUrl(): Promise<XAuthUrlResponse> {
  return apiRequest<XAuthUrlResponse>("/api/accounts/x/auth-url", {
    method: "GET",
  });
}

export async function connectX(
  code: string,
  state: string,
  entryPoint?: string
): Promise<ConnectorResponse> {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/x/callback", {
    method: "POST",
    body: {
      code,
      state,
      entry_point: entryPoint,
    },
  });
  notifyConnectorsChanged();
  return connected;
}

export async function retryXAnalysis(
  connectionId: string
): Promise<ConnectorResponse> {
  return apiRequest<ConnectorResponse>(
    "/api/accounts/x/retry-analysis",
    { method: "POST", body: { connection_id: connectionId } }
  );
}

export async function publishToX(
  text: string,
  connectionId: string,
  postId?: string,
  topicTag?: string,
  communityId?: string,
): Promise<XPublishResponse> {
  return apiRequest<XPublishResponse>("/api/accounts/x/publish", {
    method: "POST",
    body: {
      text,
      connection_id: connectionId,
      post_id: postId || undefined,
      topic_tag: topicTag || undefined,
      community_id: communityId || undefined,
    },
  });
}

export async function getAccountSettings(
  connectionId: string
): Promise<AccountSettingsResponse> {
  return apiRequest<AccountSettingsResponse>(
    `/api/accounts/${connectionId}/settings`,
    { method: "GET" }
  );
}

export async function updateAccountSettings(
  connectionId: string,
  data: AccountSettingsUpdate
): Promise<AccountSettingsResponse> {
  return apiRequest<AccountSettingsResponse>(
    `/api/accounts/${connectionId}/settings`,
    { method: "PUT", body: data }
  );
}

/** The paid "Refresh writing profile" (1 credit): metered, so never retried. */
export async function refreshVoice(connectionId: string): Promise<VoiceRefreshResponse> {
  return apiRequest<VoiceRefreshResponse>(
    `/api/accounts/${connectionId}/voice/refresh`,
    { method: "POST", retryIdempotent: false }
  );
}

export async function getLinkedInAuthUrl(): Promise<LinkedInAuthUrlResponse> {
  return apiRequest<LinkedInAuthUrlResponse>(
    "/api/accounts/linkedin/auth-url",
    { method: "GET" }
  );
}

export async function connectLinkedIn(
  code: string,
  state: string,
  entryPoint?: string
): Promise<ConnectorResponse> {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/linkedin/callback", {
    method: "POST",
    body: { code, state, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}

export interface BlueskyAuthUrlResponse {
  auth_url: string;
  state: string;
}

export async function getBlueskyAuthUrl(
  handle?: string
): Promise<BlueskyAuthUrlResponse> {
  return apiRequest<BlueskyAuthUrlResponse>("/api/accounts/bluesky/auth-url", {
    method: "POST",
    body: { handle: handle?.trim() || undefined },
  });
}

export async function connectBluesky(
  code: string,
  state: string,
  iss?: string,
  entryPoint?: string
): Promise<ConnectorResponse> {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/bluesky/callback", {
    method: "POST",
    body: { code, state, iss, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}

export async function retryBlueskyAnalysis(
  connectionId: string
): Promise<ConnectorResponse> {
  return apiRequest<ConnectorResponse>("/api/accounts/bluesky/retry-analysis", {
    method: "POST",
    body: { connection_id: connectionId },
  });
}

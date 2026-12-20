/**
 * The first turn a page hands to a chat it navigates to: its text under
 * `pending_message_<id>`, its photos under `pending_attachments_<id>` (Studio's
 * own pages write the text key directly) and the start composer's image settings
 * under `pending_image_defaults_<id>`, and a source shared from
 * Chrome under `pending_capture_<id>` (its bubble shows it while the turn goes out),
 * and the skills' and elements' slugs its text names under
 * `pending_slugs_<id>` (its bubble colours them at once), and its video inputs — the pill, the photos' roles,
 * the reference videos and audio — under `pending_video_defaults_<id>`, and the saved posts it brings under
 * `pending_posts_<id>`. `useChatSession` takes it on load and sends it as the first turn —
 * photos alone are a turn too.
 */
import { safeLocalStorage, safeSessionStorage } from "@/lib/safeStorage";
import type { PostPreview } from "@/types/attachedPost";
import type { ChatPhoto, ImageDefaults, ImageTurnRequest, SharedSource, VideoDefaults } from "@/types/session";

const messageKey = (sessionId: string) => `pending_message_${sessionId}`;
const photosKey = (sessionId: string) => `pending_attachments_${sessionId}`;
const defaultsKey = (sessionId: string) => `pending_image_defaults_${sessionId}`;
const imageKey = (sessionId: string) => `pending_image_turn_${sessionId}`;
const captureKey = (sessionId: string) => `pending_capture_${sessionId}`;
const slugsKey = (sessionId: string) => `pending_slugs_${sessionId}`;
const videoKey = (sessionId: string) => `pending_video_defaults_${sessionId}`;
const postsKey = (sessionId: string) => `pending_posts_${sessionId}`;

/** The `/slug`s and `@slug`s of a turn's text, lowercase. */
export interface TurnSlugs {
  skills: string[];
  elements: string[];
}

export function setPendingTurn(
  sessionId: string, message: string, photos: ChatPhoto[] = [], imageDefaults?: ImageDefaults, capture?: SharedSource,
  slugs?: TurnSlugs, imageTurn?: ImageTurnRequest, videoDefaults?: VideoDefaults,
  posts: readonly PostPreview[] = [],
): void {
  safeSessionStorage.setItem(messageKey(sessionId), message);
  if (photos.length) safeSessionStorage.setItem(photosKey(sessionId), JSON.stringify(photos));
  if (imageDefaults) safeSessionStorage.setItem(defaultsKey(sessionId), JSON.stringify(imageDefaults));
  if (imageTurn) safeSessionStorage.setItem(imageKey(sessionId), JSON.stringify(imageTurn));
  else safeSessionStorage.removeItem(imageKey(sessionId));
  if (capture) safeSessionStorage.setItem(captureKey(sessionId), JSON.stringify(capture));
  if (slugs && (slugs.skills.length || slugs.elements.length)) safeSessionStorage.setItem(slugsKey(sessionId), JSON.stringify(slugs));
  if (videoDefaults) safeSessionStorage.setItem(videoKey(sessionId), JSON.stringify(videoDefaults));
  else safeSessionStorage.removeItem(videoKey(sessionId));
  if (posts.length) safeSessionStorage.setItem(postsKey(sessionId), JSON.stringify(posts));
  else safeSessionStorage.removeItem(postsKey(sessionId));
}

/** The first turn's video inputs as the composer sent them (the server checks each one). */
function readVideoDefaults(sessionId: string): VideoDefaults | null {
  const raw = safeSessionStorage.getItem(videoKey(sessionId));
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed as VideoDefaults : null;
  } catch {
    return null;
  }
}

function readImageTurn(sessionId: string): ImageTurnRequest | null {
  const raw = safeSessionStorage.getItem(imageKey(sessionId));
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    const turn = parsed as Partial<ImageTurnRequest>;
    return typeof turn.prompt === "string" && typeof turn.model === "string" &&
      typeof turn.aspect === "string" && typeof turn.idempotencyKey === "string" &&
      Array.isArray(turn.references) && !!turn.target && (turn.target.kind === "chat" || turn.target.kind === "post")
      ? turn as ImageTurnRequest : null;
  } catch { return null; }
}

function readSlugs(sessionId: string): TurnSlugs | null {
  const raw = safeSessionStorage.getItem(slugsKey(sessionId));
  if (!raw) return null;
  const strings = (value: unknown) => (Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : []);
  try {
    const parsed = JSON.parse(raw) as Partial<TurnSlugs> | null;
    return parsed && typeof parsed === "object" ? { skills: strings(parsed.skills), elements: strings(parsed.elements) } : null;
  } catch {
    return null;
  }
}

function readCapture(sessionId: string): SharedSource | null {
  const raw = safeSessionStorage.getItem(captureKey(sessionId));
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<SharedSource> | null;
    if (!parsed || (parsed.kind !== "page" && parsed.kind !== "selection" && parsed.kind !== "post") || typeof parsed.url !== "string") return null;
    return {
      kind: parsed.kind,
      url: parsed.url,
      title: typeof parsed.title === "string" ? parsed.title : "",
      text: typeof parsed.text === "string" ? parsed.text : "",
    };
  } catch {
    return null;
  }
}

function readDefaults(sessionId: string): ImageDefaults | null {
  const raw = safeSessionStorage.getItem(defaultsKey(sessionId));
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown> | null;
    if (!parsed || typeof parsed !== "object") return null;
    return {
      ...(typeof parsed.model === "string" ? { model: parsed.model } : {}),
      ...(typeof parsed.aspect === "string" ? { aspect: parsed.aspect } : {}),
      ...(typeof parsed.aspectPicked === "boolean" ? { aspectPicked: parsed.aspectPicked } : {}),
      ...(typeof parsed.resolution === "string" ? { resolution: parsed.resolution } : {}),
      ...(parsed.asked === true ? { asked: true } : {}),
    };
  } catch {
    return null;
  }
}

/** A stored list of things with an id (the turn's photos, its posts). */
function readItems<T extends { id: string }>(key: string): T[] {
  const raw = safeSessionStorage.getItem(key);
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed)
      ? parsed.filter((p): p is T => !!p && typeof p === "object" && typeof (p as T).id === "string")
      : [];
  } catch {
    return [];
  }
}

const readPhotos = (sessionId: string) => readItems<ChatPhoto>(photosKey(sessionId));

const handoffKey = (sessionId: string) => `pending_handoff_${sessionId}`;
const turnKeys = (sessionId: string) =>
  [messageKey, photosKey, defaultsKey, imageKey, captureKey, slugsKey, videoKey, postsKey].map((key) => key(sessionId));
/** A hand-off another tab has not taken in this long is dropped unread. */
const HANDOFF_MAX_AGE_MS = 10 * 60 * 1000;

/**
 * The pending turn, as `setPendingTurn` just wrote it, moved for the chat's own new tab (the post
 * editor's Create image / Create video opens the chat in a new tab, the post stays): sessionStorage is the tab's
 * own, so it goes to localStorage once, taken (and removed) by the first tab that opens that chat.
 */
export function handOffPendingTurn(sessionId: string): void {
  const values: Record<string, string> = {};
  for (const key of turnKeys(sessionId)) {
    const value = safeSessionStorage.getItem(key);
    if (value !== null) values[key] = value;
    safeSessionStorage.removeItem(key);
  }
  safeLocalStorage.setItem(handoffKey(sessionId), JSON.stringify({ at: Date.now(), values }));
}

/** A hand-off for this chat (`handOffPendingTurn`) becomes this tab's pending turn. */
function adoptHandoff(sessionId: string): void {
  const raw = safeLocalStorage.getItem(handoffKey(sessionId));
  if (!raw) return;
  safeLocalStorage.removeItem(handoffKey(sessionId));
  try {
    const parsed = JSON.parse(raw) as { at?: unknown; values?: unknown } | null;
    if (!parsed || typeof parsed.at !== "number" || Date.now() - parsed.at > HANDOFF_MAX_AGE_MS) return;
    if (!parsed.values || typeof parsed.values !== "object") return;
    const allowed = new Set(turnKeys(sessionId));
    for (const [key, value] of Object.entries(parsed.values as Record<string, unknown>)) {
      if (allowed.has(key) && typeof value === "string") safeSessionStorage.setItem(key, value);
    }
  } catch {
    // A malformed hand-off is no turn.
  }
}

/** Look without consuming: a new turn must not read task status before dispatch. */
export function hasPendingTurn(sessionId: string): boolean {
  adoptHandoff(sessionId);
  return Boolean(safeSessionStorage.getItem(messageKey(sessionId))) || readPhotos(sessionId).length > 0;
}

/** Read and clear the pending turn; `content` is null, `photos` empty and `imageDefaults`, `capture` and `slugs` null when there is none. */
export function takePendingTurn(sessionId: string): {
  content: string | null; photos: ChatPhoto[]; imageDefaults: ImageDefaults | null; capture: SharedSource | null;
  slugs: TurnSlugs | null; imageTurn?: ImageTurnRequest; videoDefaults?: VideoDefaults; posts?: PostPreview[];
} {
  adoptHandoff(sessionId);
  const content = safeSessionStorage.getItem(messageKey(sessionId));
  const photos = readPhotos(sessionId);
  const imageDefaults = readDefaults(sessionId);
  const capture = readCapture(sessionId);
  const slugs = readSlugs(sessionId);
  const imageTurn = readImageTurn(sessionId);
  const videoDefaults = readVideoDefaults(sessionId);
  const posts = readItems<PostPreview>(postsKey(sessionId));
  safeSessionStorage.removeItem(postsKey(sessionId));
  safeSessionStorage.removeItem(imageKey(sessionId));
  safeSessionStorage.removeItem(videoKey(sessionId));
  safeSessionStorage.removeItem(messageKey(sessionId));
  safeSessionStorage.removeItem(photosKey(sessionId));
  safeSessionStorage.removeItem(defaultsKey(sessionId));
  safeSessionStorage.removeItem(captureKey(sessionId));
  safeSessionStorage.removeItem(slugsKey(sessionId));
  return { content, photos, imageDefaults, capture, slugs, ...(imageTurn ? { imageTurn } : {}), ...(videoDefaults ? { videoDefaults } : {}), ...(posts.length ? { posts } : {}) };
}

/** A pending bubble's slugs: what it draws in colour. */
export function bubbleSlugs(slugs: TurnSlugs | null): { skillSlugs?: ReadonlySet<string>; elementSlugs?: ReadonlySet<string> } {
  return {
    ...(slugs?.skills.length ? { skillSlugs: new Set(slugs.skills) } : {}),
    ...(slugs?.elements.length ? { elementSlugs: new Set(slugs.elements) } : {}),
  };
}

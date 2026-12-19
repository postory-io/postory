/**
 * "Share to Postory" from Chrome: the extension opens
 * `/app#postory-capture=<base64url of UTF-8 JSON>` with one page or one
 * selection. The JSON is `{"v":1,"kind":"page"|"selection","url","title","text"}`
 * — the contract the extension (`extension/`) writes; change both together.
 *
 * Any site can link to `/app#postory-capture=…`, so the payload is untrusted:
 * http(s) URLs only, bounded fields, plain text. A text over the limit is
 * refused with its own notice, never cut short (the extension refuses first);
 * a title over its limit is cut (a label).
 */

/** The fragment key the extension writes. Also in the telemetry URL scrubber (scrubSensitiveUrl). */
export const CAPTURE_PARAM = "postory-capture";

export const CAPTURE_LIMITS = {
  url: 2048,
  /** In code points, as the extension and the server count: a longer title is cut, never refused (it is a label). */
  title: 300,
  /** In UTF-16 code units (`String.length`), as the extension counts; the server's 10 000 code points hold it. */
  text: 10_000,
} as const;

/** Past this the payload cannot hold a text within the limit (CJK/emoji worst case, base64 + JSON). */
const MAX_RAW_CHARS = 200_000;

export type CaptureKind = "page" | "selection";

export interface StartCapture {
  kind: CaptureKind;
  url: string;
  /** The source's host, shown as "from <host>". */
  host: string;
  title: string;
  /** The selected text; "" for a page. */
  text: string;
}

export type CaptureRefusal = "unreadable" | "text_too_long";

export type CaptureRead = { ok: true; capture: StartCapture } | { ok: false; reason: CaptureRefusal };

const UNREADABLE: CaptureRead = { ok: false, reason: "unreadable" };

/** The capture param's raw value in a `location.hash`, or null when it has none. */
export function readCaptureParam(hash: string): string | null {
  const body = hash.startsWith("#") ? hash.slice(1) : hash;
  for (const part of body.split("&")) {
    if (!part.startsWith(`${CAPTURE_PARAM}=`)) continue;
    const value = part.slice(CAPTURE_PARAM.length + 1);
    try {
      return decodeURIComponent(value);
    } catch {
      return value;
    }
  }
  return null;
}

/** `hash` without the capture param ("" when nothing else was there). */
export function stripCaptureParam(hash: string): string {
  const body = hash.startsWith("#") ? hash.slice(1) : hash;
  const rest = body.split("&").filter((part) => part !== CAPTURE_PARAM && !part.startsWith(`${CAPTURE_PARAM}=`));
  const joined = rest.filter(Boolean).join("&");
  return joined ? `#${joined}` : "";
}

function decodeBase64Url(raw: string): string | null {
  const b64 = raw.replace(/-/g, "+").replace(/_/g, "/").replace(/=+$/, "");
  if (!/^[A-Za-z0-9+/]*$/.test(b64) || b64.length % 4 === 1) return null;
  try {
    const binary = atob(b64 + "=".repeat((4 - (b64.length % 4)) % 4));
    const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0));
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
}

/** Plain text: line breaks normalised, control characters other than tab and newline dropped. */
function plainText(text: string): string {
  return text.replace(/\r\n?/g, "\n").replace(/[\u0000-\u0008\u000B-\u001F\u007F]/g, "");
}

function httpUrl(value: unknown): URL | null {
  if (typeof value !== "string" || !value || value.length > CAPTURE_LIMITS.url) return null;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

/** Decode and validate one capture param value. */
export function decodeCapture(raw: string): CaptureRead {
  if (!raw) return UNREADABLE;
  if (raw.length > MAX_RAW_CHARS) return { ok: false, reason: "text_too_long" };
  const json = decodeBase64Url(raw);
  if (json === null) return UNREADABLE;
  let data: unknown;
  try {
    data = JSON.parse(json);
  } catch {
    return UNREADABLE;
  }
  if (typeof data !== "object" || data === null || Array.isArray(data)) return UNREADABLE;
  const { v, kind, url, title, text } = data as Record<string, unknown>;
  if (v !== 1 || (kind !== "page" && kind !== "selection")) return UNREADABLE;
  const parsed = httpUrl(url);
  if (!parsed) return UNREADABLE;
  if (title !== undefined && typeof title !== "string") return UNREADABLE;
  // By code points, as the extension cuts it: an emoji is one, not two UTF-16 units.
  const cleanTitle = [...plainText(title ?? "").replace(/\s+/g, " ").trim()].slice(0, CAPTURE_LIMITS.title).join("").trim();
  let cleanText = "";
  if (kind === "selection") {
    if (typeof text !== "string") return UNREADABLE;
    cleanText = plainText(text).trim();
    if (!cleanText) return UNREADABLE;
    if (cleanText.length > CAPTURE_LIMITS.text) return { ok: false, reason: "text_too_long" };
  }
  return {
    ok: true,
    capture: { kind, url: parsed.href, host: parsed.host, title: cleanTitle, text: cleanText },
  };
}

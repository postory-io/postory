/**
 * How long a post is, counted the way each platform counts it — the front's one
 * counter, a port of the backend's `back/app/services/post_length.py` (draft
 * validation, Studio's char-limit check and X publish use that one; keep the two
 * in step, the same inputs give the same numbers).
 *
 * - **X** — weighted length (twitter-text v3): NFC; a link — with or without
 *   `https://`, any TLD on X's list (`xTlds.ts`) — weighs 23 whatever its length;
 *   an emoji (a whole ZWJ / skin-tone / flag / keycap sequence) 2; a code point in
 *   U+0000–U+10FF or U+2000–200D, 2010–201F, 2032–2037 weighs 1; everything else
 *   (CJK, '…', '•', '→') 2.
 * - Graphemes (Bluesky).
 * - **Mastodon** — graphemes, an `https://` link as its server's own number (23 by default) and
 *   `@user@server` as `@user`: what its `StatusLengthValidator` counts.
 * - LinkedIn and Telegram — UTF-16 code units (JS `string.length`; LinkedIn's composer,
 *   measured 11-21: 👍 2, a family ZWJ emoji 8, a math-bold letter 2).
 * - Code points (Threads and networks declaring `code_points`).
 *
 * Safari ≥ 14 (browserslist): NO regex lookbehind — the backend's two
 * lookbehinds are checked in code on the character before each match (see the
 * header of `xLinks.ts` for what a lookbehind did to that module). `\p{…}` with
 * the `u` flag is fine there; Extended_Pictographic is guarded anyway.
 */
import { networkDescriptor, type NetworkDescriptor } from "@/lib/networkLimits"
import { X_TLDS } from "@/lib/xTlds"

export const X_URL_WEIGHT = 23

const LIGHT: ReadonlyArray<readonly [number, number]> = [
  [0x0000, 0x10ff], [0x2000, 0x200d], [0x2010, 0x201f], [0x2032, 0x2037],
]

const LATIN_ACCENTS =
  "\\u00c0-\\u00d6\\u00d8-\\u00f6\\u00f8-\\u00ff\\u0100-\\u024f\\u0253\\u0254\\u0256\\u0257" +
  "\\u0259\\u025b\\u0263\\u0268\\u026f\\u0272\\u0289\\u028b\\u02bb\\u0300-\\u036f\\u1e00-\\u1eff"
const CYRILLIC = "\\u0400-\\u04ff"
const PATH_CHARS = `a-z0-9${CYRILLIC}${LATIN_ACCENTS}!*';:=+,.$/%#\\[\\]\\-\\u2013_~&|@`
const PATH_END = `a-z0-9${CYRILLIC}${LATIN_ACCENTS}+\\-=_#/`
/** A balanced `(...)` inside a path (Wikipedia links) stays part of the link. */
const PAREN = `\\([${PATH_CHARS}]*\\)`
const QUERY_CHARS = "a-z0-9!?*'();:&=+$/%#\\[\\]\\-_.,~|@"
const QUERY_END = "a-z0-9\\-_&=#/"
/** Python `regex`'s Unicode `\w`. */
const WORD = "\\p{Alphabetic}\\p{M}\\p{Nd}\\p{Pc}\\p{Join_Control}"

/** The backend's lookbehinds: no link starts after these characters. */
const BEFORE_ANY_LINK = /[a-z0-9@＠$#＃]/iu
const BEFORE_BARE_DOMAIN = /[\-_./]/u

/** The top-level domains X, and Mastodon with it, reads as a link's. */
function tldPattern(): string {
  const tlds = [...new Set(X_TLDS)].sort((a, b) => b.length - a.length).join("|")
  return `(?:${tlds}|xn--[\\-0-9a-z]+)(?=[^0-9a-z@+\\-]|$)`
}

let urlRe: RegExp | null = null

/** Group 1 is set when the `https?://` branch matched; else the bare-domain one did. */
function urlRegex(): RegExp {
  if (urlRe) return urlRe
  const tld = tldPattern()
  urlRe = new RegExp(
    `(?:(https?://(?:[${WORD}\\-]+\\.)+${tld})` +
      `|(?:[\\-a-z0-9${LATIN_ACCENTS}]+\\.)+${tld})` +
      `(?::\\p{Nd}+)?` +
      `(?:/(?:(?:[${PATH_CHARS}]|${PAREN})*(?:[${PATH_END}]|${PAREN}))?)?` +
      `(?:\\?[${QUERY_CHARS}]*[${QUERY_END}])?`,
    "giu",
  )
  return urlRe
}

let emojiRe: RegExp | null = null

function emojiRegex(): RegExp {
  if (emojiRe) return emojiRe
  const rest = "|[\\u{1F1E6}-\\u{1F1FF}]{2}|[0-9#*]\\uFE0F?\\u20E3"
  try {
    emojiRe = new RegExp(`\\p{Extended_Pictographic}${rest}`, "u")
  } catch {
    // An engine without Extended_Pictographic: the emoji blocks themselves.
    emojiRe = new RegExp(
      "[\\u00A9\\u00AE\\u203C\\u2049\\u2122\\u2139\\u2194-\\u21AA\\u231A-\\u23FF\\u24C2" +
        "\\u25AA-\\u25FE\\u2600-\\u27BF\\u2934\\u2935\\u2B05-\\u2B55\\u3030\\u303D\\u3297\\u3299" +
        `\\u{1F000}-\\u{1FAFF}]${rest}`,
      "u",
    )
  }
  return emojiRe
}

/** Extended grapheme clusters' approximation where `Intl.Segmenter` is missing. */
const CLUSTER_FALLBACK =
  /\r\n|(?:[\u{1F1E6}-\u{1F1FF}]{2}|[\s\S])(?:‍[\s\S]|[\p{M}️⃣\u{1F3FB}-\u{1F3FF}\u{E0020}-\u{E007F}])*/gu

let segmenter: Intl.Segmenter | null | undefined

function graphemes(text: string): string[] {
  if (segmenter === undefined) {
    segmenter = typeof Intl !== "undefined" && typeof Intl.Segmenter === "function"
      ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
      : null
  }
  if (segmenter) return Array.from(segmenter.segment(text), (s) => s.segment)
  return text.match(CLUSTER_FALLBACK) ?? []
}

function normalise(text: string): string {
  return text.normalize("NFC").replace(/\r\n/g, "\n").replace(/\r/g, "\n")
}

function codePointWeight(cp: number): number {
  return LIGHT.some(([lo, hi]) => lo <= cp && cp <= hi) ? 1 : 2
}

function plainWeight(chunk: string): number {
  let total = 0
  for (const cluster of graphemes(chunk)) {
    if (emojiRegex().test(cluster)) {
      total += 2
      continue
    }
    for (const ch of cluster) total += codePointWeight(ch.codePointAt(0) ?? 0)
  }
  return total
}

/** The [start, end) spans X turns into links in normalised `norm`. */
function linkSpans(norm: string): Array<[number, number]> {
  const spans: Array<[number, number]> = []
  if (!norm.includes(".")) return spans
  const re = urlRegex()
  re.lastIndex = 0
  let m: RegExpExecArray | null
  while ((m = re.exec(norm)) !== null) {
    const before = m.index > 0 ? norm[m.index - 1] : ""
    const emailLocalPart = m[1] === undefined && /^[.\w+-]*@/.test(norm.slice(m.index + m[0].length))
    const allowed = !emailLocalPart && (!before || (
      !BEFORE_ANY_LINK.test(before) && (m[1] !== undefined || !BEFORE_BARE_DOMAIN.test(before))
    ))
    if (allowed) {
      spans.push([m.index, m.index + m[0].length])
    } else {
      // The lookbehind failed here: retry from the next code point, as the backend does.
      re.lastIndex = m.index + ((norm.codePointAt(m.index) ?? 0) > 0xffff ? 2 : 1)
    }
  }
  return spans
}

/**
 * The [start, end) spans of `text`, as given, that X turns into links — for a
 * caller that must leave them alone (the font generator keeps links plain).
 * Counting normalises first (`xLinks`, `xWeightedLength`).
 */
export function xLinkSpans(text: string): Array<[number, number]> {
  return linkSpans(text)
}

/** The spans X turns into links (each weighs 23). */
export function xLinks(text: string): string[] {
  if (!text.includes(".")) return []
  const norm = normalise(text)
  return linkSpans(norm).map(([start, end]) => norm.slice(start, end))
}

/** X's weighted length of `text` (twitter-text v3 `weightedLength`). */
export function xWeightedLength(text: string): number {
  const norm = normalise(text || "")
  let total = 0
  let pos = 0
  for (const [start, end] of linkSpans(norm)) {
    total += plainWeight(norm.slice(pos, start)) + X_URL_WEIGHT
    pos = end
  }
  return total + plainWeight(norm.slice(pos))
}

export function graphemeLength(text: string): number {
  return graphemes(text || "").length
}

/** What a Mastodon server takes for a link when it names no number of its own. */
const MASTODON_URL_CHARS = 23
/** Past these the text counts as written, as on the server. */
const MASTODON_MAX_DOMAIN = 253
const MASTODON_MAX_URL = 4096

const HOST_LABEL = "[\\p{L}\\p{M}\\p{Nd}\\p{Pc}]+"
const MASTODON_MENTION =
  `@([a-z0-9_]+(?:[.\\-]+[a-z0-9_]+)*)@(${HOST_LABEL}(?:[.\\-]+${HOST_LABEL})*)`
const NOT_AFTER_MENTION = new RegExp(`^(?:[@＠${LATIN_ACCENTS}]|://)`, "iu")
const NOT_BEFORE_MENTION = new RegExp(`[=/${WORD}]$`, "u")

let mastodonUrlRe: RegExp | null = null

function mastodonUrlRegex(): RegExp {
  if (mastodonUrlRe) return mastodonUrlRe
  const path = "[^\\p{White_Space}<>()?]"
  const paren = `\\(${path}+\\)`
  const pathEnd = `[^\\p{White_Space}()?!*"'「」<>;:=,.$%\\[\\]~&\\|@]`
  const uchars = "\\u00A0-\\uD7FF\\uF900-\\uFDCF\\uFDF0-\\uFFEF\\u{10000}-\\u{EFFFD}"
  mastodonUrlRe = new RegExp(
    `https?://(?:[${WORD}\\-]+\\.)+${tldPattern()}(?::\\p{Nd}+)?` +
      `(?:/(?:(?:${path}|${paren})*(?:${pathEnd}|${paren}))?)?` +
      `(?:\\?[a-z0-9!?*'();:&=+$/%#\\[\\]\\-_.,~\\|@\\^${uchars}]*[a-z0-9_&=#/\\-${uchars}])?`,
    "giu",
  )
  return mastodonUrlRe
}

/** Each match of `re` the character before it allows (no lookbehind, see the header). */
function* allowedMatches(re: RegExp, text: string, allowed: (before: string) => boolean): Generator<RegExpExecArray> {
  re.lastIndex = 0
  let m: RegExpExecArray | null
  while ((m = re.exec(text)) !== null) {
    if (allowed(Array.from(text.slice(Math.max(0, m.index - 2), m.index)).pop() ?? "")) yield m
    else re.lastIndex = m.index + 1
  }
}

/** `text`'s length as a Mastodon server counts it; `urlChars`: that server's number for a link. */
export function mastodonLength(text: string, urlChars: number = MASTODON_URL_CHARS): number {
  const spans: Array<[number, number, string]> = []
  const links: Array<[number, number]> = []
  if (text.includes("://")) {
    for (const m of allowedMatches(mastodonUrlRegex(), text, (before) => !BEFORE_ANY_LINK.test(before))) {
      const end = m.index + m[0].length
      links.push([m.index, end])
      if (Array.from(m[0]).length <= MASTODON_MAX_URL) spans.push([m.index, end, "x".repeat(urlChars)])
    }
  }
  if (text.includes("@")) {
    for (const m of allowedMatches(new RegExp(MASTODON_MENTION, "giu"), text, (before) => !NOT_BEFORE_MENTION.test(before))) {
      const end = m.index + m[0].length
      if (Array.from(m[2]).length > MASTODON_MAX_DOMAIN || NOT_AFTER_MENTION.test(text.slice(end, end + 3))) continue
      if (!links.some(([from, to]) => from < end && m.index < to)) spans.push([m.index, end, `@${m[1]}`])
    }
  }
  let counted = ""
  let pos = 0
  for (const [start, end, as] of spans.sort((a, b) => a[0] - b[0])) {
    counted += text.slice(pos, start) + as
    pos = end
  }
  return graphemeLength(counted + text.slice(pos))
}

// Public writing tools also count without loading the signed-in user's catalog.
const offlineCounting: Readonly<Partial<Record<string, NetworkDescriptor["counting"]>>> = {
  x: "x_weighted", bluesky: "graphemes", mastodon: "mastodon_weighted", linkedin: "utf16",
}

export function countingMode(platform: string | null | undefined): NetworkDescriptor["counting"] {
  return networkDescriptor(platform)?.counting ?? offlineCounting[platform ?? ""] ?? "code_points"
}

/** `text`'s length as `platform` counts it; `urlChars`: a link's length on the account's own server (Mastodon). */
export function postLength(
  platform: string | null | undefined, text: string | null | undefined, urlChars?: number | null,
): number {
  const value = text || ""
  switch (countingMode(platform)) {
    case "x_weighted": return xWeightedLength(value)
    case "graphemes": return graphemeLength(value)
    case "mastodon_weighted": return mastodonLength(value, urlChars ?? undefined)
    case "utf16": return value.length
    default: return Array.from(value).length
  }
}

/**
 * The longest prefix of `text` (normalised) whose X weighted length is at most
 * `max` — never splitting a link (it weighs 23 as a whole) or a grapheme.
 */
export function xWeightedPrefix(text: string, max: number): string {
  const norm = normalise(text || "")
  let total = 0
  let pos = 0
  const fits = (chunk: string): number => {
    for (const cluster of graphemes(chunk)) {
      const w = plainWeight(cluster)
      if (total + w > max) return -1
      total += w
      pos += cluster.length
    }
    return pos
  }
  for (const [start, end] of linkSpans(norm)) {
    if (fits(norm.slice(pos, start)) < 0) return norm.slice(0, pos)
    if (total + X_URL_WEIGHT > max) return norm.slice(0, pos)
    total += X_URL_WEIGHT
    pos = end
  }
  fits(norm.slice(pos))
  return norm.slice(0, pos)
}

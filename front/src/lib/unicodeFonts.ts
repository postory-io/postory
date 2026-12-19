/**
 * Unicode "fonts" for post text: plain ASCII letters and digits mapped to the
 * styled look-alikes Unicode carries (Mathematical Alphanumeric Symbols, the
 * Letterlike holes, small capitals, enclosed letters) or decorated with a
 * combining mark (strikethrough, underline) — and back again.
 *
 * The holes: Unicode assigned some styled letters before the math block, so the
 * block leaves those code points reserved (no glyph, tofu) and the letter lives
 * in Letterlike Symbols instead — italic h is ℎ, script B is ℬ, fraktur C is ℭ,
 * double-struck R is ℝ. `HOLES` maps each one; a reserved code point is never
 * emitted.
 *
 * What is not an ASCII letter or digit (accents, Cyrillic, emoji, punctuation,
 * line breaks) passes through unchanged. So does what X reads as a token: a
 * link (`postLength`'s own X link detection), an @mention, a #hashtag or a
 * $cashtag — styled, a link is dead, a mention notifies no one and a hashtag is
 * just text, so styling leaves them plain. Pure functions, no DOM: the converter
 * is shared by the free X font generator and its tests.
 */
import { xLinkSpans } from "@/lib/postLength"


export type LetterStyleId =
  | "bold"
  | "sansBold"
  | "italic"
  | "boldItalic"
  | "sansItalic"
  | "sansBoldItalic"
  | "script"
  | "boldScript"
  | "fraktur"
  | "boldFraktur"
  | "doubleStruck"
  | "monospace"
  | "sans"
  | "smallCaps"
  | "circled"
  | "squared"

export type MarkStyleId = "strikethrough" | "underline"

export type FontStyleId = LetterStyleId | MarkStyleId

/** Where a math-block alphabet starts: its A, its a and (if it has one) its 0. */
interface MathAlphabet {
  upper: number
  lower: number
  digits?: number
}

const MATH: Record<Exclude<LetterStyleId, "smallCaps" | "circled" | "squared">, MathAlphabet> = {
  bold: { upper: 0x1d400, lower: 0x1d41a, digits: 0x1d7ce },
  italic: { upper: 0x1d434, lower: 0x1d44e },
  boldItalic: { upper: 0x1d468, lower: 0x1d482, digits: 0x1d7ce },
  script: { upper: 0x1d49c, lower: 0x1d4b6 },
  boldScript: { upper: 0x1d4d0, lower: 0x1d4ea },
  fraktur: { upper: 0x1d504, lower: 0x1d51e },
  doubleStruck: { upper: 0x1d538, lower: 0x1d552, digits: 0x1d7d8 },
  boldFraktur: { upper: 0x1d56c, lower: 0x1d586 },
  sans: { upper: 0x1d5a0, lower: 0x1d5ba, digits: 0x1d7e2 },
  sansBold: { upper: 0x1d5d4, lower: 0x1d5ee, digits: 0x1d7ec },
  sansItalic: { upper: 0x1d608, lower: 0x1d622 },
  sansBoldItalic: { upper: 0x1d63c, lower: 0x1d656, digits: 0x1d7ec },
  monospace: { upper: 0x1d670, lower: 0x1d68a, digits: 0x1d7f6 },
}

/** The reserved code points of the math block, and the Letterlike letter that stands in. */
export const HOLES: Partial<Record<LetterStyleId, Record<string, string>>> = {
  italic: { h: "ℎ" },
  script: {
    B: "ℬ", E: "ℰ", F: "ℱ", H: "ℋ", I: "ℐ", L: "ℒ", M: "ℳ", R: "ℛ",
    e: "ℯ", g: "ℊ", o: "ℴ",
  },
  fraktur: { C: "ℭ", H: "ℌ", I: "ℑ", R: "ℜ", Z: "ℨ" },
  doubleStruck: { C: "ℂ", H: "ℍ", N: "ℕ", P: "ℙ", Q: "ℚ", R: "ℝ", Z: "ℤ" },
}

/** Small capitals for a–z. No small capital x exists, so x stays x; q is the usual ǫ. */
const SMALL_CAPS = "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ"

const STRIKE = "̶"
const UNDERLINE = "̲"
const MARKS: Record<MarkStyleId, string> = { strikethrough: STRIKE, underline: UNDERLINE }

const A = 0x41
const LOWER_A = 0x61
const ZERO = 0x30

/** The styled form of one ASCII letter or digit, or null when the style has none. */
function styledChar(style: LetterStyleId, ch: string): string | null {
  const cp = ch.codePointAt(0) ?? 0
  const isUpper = cp >= A && cp < A + 26
  const isLower = cp >= LOWER_A && cp < LOWER_A + 26
  const isDigit = cp >= ZERO && cp < ZERO + 10
  if (!isUpper && !isLower && !isDigit) return null

  const hole = HOLES[style]?.[ch]
  if (hole) return hole

  switch (style) {
    case "smallCaps":
      return isLower ? [...SMALL_CAPS][cp - LOWER_A] : null
    case "circled":
      if (isUpper) return String.fromCodePoint(0x24b6 + cp - A)
      if (isLower) return String.fromCodePoint(0x24d0 + cp - LOWER_A)
      return cp === ZERO ? "⓪" : String.fromCodePoint(0x2460 + cp - ZERO - 1)
    case "squared":
      // Unicode has squared capitals only: a lower-case letter takes its capital.
      if (isUpper) return String.fromCodePoint(0x1f130 + cp - A)
      if (isLower) return String.fromCodePoint(0x1f130 + cp - LOWER_A)
      return null
    default: {
      const alphabet = MATH[style]
      if (isUpper) return String.fromCodePoint(alphabet.upper + cp - A)
      if (isLower) return String.fromCodePoint(alphabet.lower + cp - LOWER_A)
      return alphabet.digits === undefined ? null : String.fromCodePoint(alphabet.digits + cp - ZERO)
    }
  }
}

export const LETTER_STYLES: readonly LetterStyleId[] = [
  "bold", "sansBold", "italic", "boldItalic", "sansItalic", "sansBoldItalic", "script", "boldScript",
  "fraktur", "boldFraktur", "doubleStruck", "monospace", "sans", "smallCaps", "circled", "squared",
]
export const MARK_STYLES: readonly MarkStyleId[] = ["strikethrough", "underline"]
export const FONT_STYLES: readonly FontStyleId[] = [...LETTER_STYLES, ...MARK_STYLES]

/** Styled character → its plain ASCII letter or digit, across every letter style. */
let plainMap: Map<string, string> | null = null

function plainOf(): Map<string, string> {
  if (plainMap) return plainMap
  plainMap = new Map()
  const ascii = [
    ...Array.from({ length: 26 }, (_, i) => String.fromCharCode(A + i)),
    ...Array.from({ length: 26 }, (_, i) => String.fromCharCode(LOWER_A + i)),
    ...Array.from({ length: 10 }, (_, i) => String.fromCharCode(ZERO + i)),
  ]
  for (const style of LETTER_STYLES) {
    for (const ch of ascii) {
      const styled = styledChar(style, ch)
      // Squared folds case; its glyph reads back as the capital.
      if (styled && styled !== ch && !plainMap.has(styled)) plainMap.set(styled, ch)
    }
  }
  return plainMap
}

export function isMarkStyle(style: FontStyleId): style is MarkStyleId {
  return style === "strikethrough" || style === "underline"
}

/** Styled letters and digits back to ASCII; every other character unchanged. */
function unstyleLetters(text: string): string {
  const map = plainOf()
  let out = ""
  for (const ch of text) out += map.get(ch) ?? ch
  return out
}

function stripMarks(text: string, marks: readonly string[]): string {
  let out = ""
  for (const ch of text) if (!marks.includes(ch)) out += ch
  return out
}

let segmenter: Intl.Segmenter | null | undefined

/** User-perceived characters, so a mark lands after a whole emoji, not inside it. */
function clusters(text: string): string[] {
  if (segmenter === undefined) {
    segmenter = typeof Intl !== "undefined" && typeof Intl.Segmenter === "function"
      ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
      : null
  }
  if (segmenter) return Array.from(segmenter.segment(text), (s) => s.segment)
  return Array.from(text)
}

/**
 * `text` in `style`, tokens and all. A letter style restyles letters already in
 * another style (bold over italic gives bold) and keeps any strikethrough or
 * underline; a mark style adds its line under or through every character but
 * line breaks, never twice.
 */
function styleRun(text: string, style: FontStyleId): string {
  if (isMarkStyle(style)) {
    const mark = MARKS[style]
    return clusters(stripMarks(text, [mark]))
      .map((c) => (c === "\n" || c === "\r" || c === "\r\n" ? c : c + mark))
      .join("")
  }
  let out = ""
  for (const ch of unstyleLetters(text)) out += styledChar(style, ch) ?? ch
  return out
}

/**
 * @mention, #hashtag and $cashtag as X reads them. Safari 14 has no lookbehind:
 * the character before each match is checked in `tokenAllowed`.
 */
const TOKEN_RE = /[@＠][A-Za-z0-9_]{1,20}|[#＃][\p{L}\p{M}\p{Nd}_]+|\$[A-Za-z]{1,6}(?:[._][A-Za-z]{1,2})?(?![\p{L}\p{Nd}_])/gu
/**
 * What styling keeps plain: X's tokens, but an @handle as any network may read
 * it — up to 30 letters, digits, underscores and inner dots (Instagram's
 * @ann.lee), so no style changes whom a mention names. A dot ending the handle
 * is sentence punctuation and stays outside it.
 */
const KEEP_RE = /[@＠][A-Za-z0-9_](?:[A-Za-z0-9_]|\.(?=[A-Za-z0-9_])){0,29}|[#＃][\p{L}\p{M}\p{Nd}_]+|\$[A-Za-z]{1,6}(?:[._][A-Za-z]{1,2})?(?![\p{L}\p{Nd}_])/gu
const BEFORE_MENTION = /[A-Za-z0-9_!#$%&*@＠]/u
const BEFORE_HASHTAG = /[&\p{L}\p{M}\p{Nd}_]/u
const HAS_LETTER = /\p{L}/u

function charBefore(text: string, i: number): string {
  if (i <= 0) return ""
  const low = text.charCodeAt(i - 1)
  return low >= 0xdc00 && low <= 0xdfff && i >= 2 ? text.slice(i - 2, i) : text[i - 1]
}

function tokenAllowed(token: string, before: string): boolean {
  if (token[0] === "$") return before === "" || /\s/u.test(before)
  if (token[0] === "@" || token[0] === "＠") return !BEFORE_MENTION.test(before)
  return !BEFORE_HASHTAG.test(before) && HAS_LETTER.test(token.slice(1))
}

/**
 * `text` read as plain: each styled letter as its ASCII letter, strikethrough
 * and underline marks skipped; `at[i]` is the index in `text` of plain's code
 * unit `i`, `at[plain.length]` is `text.length`.
 */
function readPlain(text: string): { plain: string; at: number[] } {
  const map = plainOf()
  let plain = ""
  const at: number[] = []
  let i = 0
  for (const ch of text) {
    if (ch !== STRIKE && ch !== UNDERLINE) {
      const p = map.get(ch) ?? ch
      for (let k = 0; k < p.length; k++) at.push(i)
      plain += p
    }
    i += ch.length
  }
  at.push(text.length)
  return { plain, at }
}

/**
 * The [start, end) spans of `text` read as a link, @mention (an Instagram
 * handle too, `KEEP_RE`), #hashtag or $cashtag — found through any styling
 * already on them, a span ending after the marks on its last character.
 * Sorted, never overlapping.
 */
export function plainTokenSpans(text: string): Array<[number, number]> {
  const { plain, at } = readPlain(text)
  const found = xLinkSpans(plain)
  KEEP_RE.lastIndex = 0
  let m: RegExpExecArray | null
  while ((m = KEEP_RE.exec(plain)) !== null) {
    if (tokenAllowed(m[0], charBefore(plain, m.index))) found.push([m.index, m.index + m[0].length])
    else KEEP_RE.lastIndex = m.index + 1
  }
  found.sort((a, b) => a[0] - b[0])
  const merged: Array<[number, number]> = []
  for (const [a, b] of found) {
    const last = merged[merged.length - 1]
    if (last && a <= last[1]) last[1] = Math.max(last[1], b)
    else merged.push([a, b])
  }
  return merged.map(([a, b]) => [at[a], at[b]])
}

export type XEntityKind = "link" | "mention" | "hashtag" | "cashtag"

/**
 * The spans X itself turns into a link, @mention, #hashtag or $cashtag in `text`
 * as typed — styled letters are NOT read through (a styled @name is no mention
 * on X), unlike `plainTokenSpans`. Sorted, never overlapping (a link wins).
 * The Tweet preview colours these the way X does.
 */
export function xEntitySpans(text: string): Array<{ start: number; end: number; kind: XEntityKind }> {
  const out = xLinkSpans(text).map(([start, end]) => ({ start, end, kind: "link" as XEntityKind }))
  TOKEN_RE.lastIndex = 0
  let m: RegExpExecArray | null
  while ((m = TOKEN_RE.exec(text)) !== null) {
    const start = m.index
    const end = start + m[0].length
    if (!tokenAllowed(m[0], charBefore(text, start))) {
      TOKEN_RE.lastIndex = start + 1
      continue
    }
    if (out.some((s) => s.start < end && s.end > start)) continue
    const c = m[0][0]
    out.push({ start, end, kind: c === "$" ? "cashtag" : c === "#" || c === "＃" ? "hashtag" : "mention" })
  }
  return out.sort((a, b) => a.start - b.start)
}

/** Whitespace, its strikethrough and underline marks included, at a run's start and end. */
const LEAD_SPACE = /^(?:\s[\u0336\u0332]*)+/u
const TRAIL_SPACE = /(?:\s[\u0336\u0332]*)+$/u

/**
 * `styleRun` on the text between tokens. A mark style leaves the whitespace that
 * touches a token plain, so no line hangs off the space before a link or #tag.
 */
function styleBetween(text: string, style: FontStyleId, afterToken: boolean, beforeToken: boolean): string {
  if (!isMarkStyle(style) || (!afterToken && !beforeToken)) return styleRun(text, style)
  const lead = afterToken ? (LEAD_SPACE.exec(text)?.[0] ?? "") : ""
  if (lead.length === text.length) return stripMarks(text, [STRIKE, UNDERLINE])
  const trail = beforeToken ? (TRAIL_SPACE.exec(text)?.[0] ?? "") : ""
  const mid = text.slice(lead.length, text.length - trail.length)
  return stripMarks(lead, [STRIKE, UNDERLINE]) + styleRun(mid, style) + stripMarks(trail, [STRIKE, UNDERLINE])
}

/**
 * `text` with its [start, end) range in `style`, and the range the styled part
 * now covers. Links, mentions, hashtags and cashtags in it come out plain; one
 * the range only cuts into is made plain whole, so the range grows to hold it.
 */
export function styleRange(
  text: string,
  style: FontStyleId,
  start: number,
  end: number,
): { text: string; start: number; end: number } {
  const tokens = plainTokenSpans(text).filter(([a, b]) => a < end && b > start)
  const from = Math.min(start, ...tokens.map(([a]) => a))
  const to = Math.max(end, ...tokens.map(([, b]) => b))
  let out = ""
  let pos = from
  let afterToken = false
  for (const [a, b] of tokens) {
    out += styleBetween(text.slice(pos, a), style, afterToken, true) + clearFormatting(text.slice(a, b))
    pos = b
    afterToken = true
  }
  out += styleBetween(text.slice(pos, to), style, afterToken, false)
  return { text: text.slice(0, from) + out + text.slice(to), start: from, end: from + out.length }
}

/** `text` in `style`, its links, mentions, hashtags and cashtags left plain. */
export function applyStyle(text: string, style: FontStyleId): string {
  return styleRange(text, style, 0, text.length).text
}

/** Every styled letter and digit back to ASCII, strikethrough and underline removed. */
export function clearFormatting(text: string): string {
  return unstyleLetters(stripMarks(text, [STRIKE, UNDERLINE]))
}

/** Whether `text` holds anything `clearFormatting` would change. */
export function hasFormatting(text: string): boolean {
  return clearFormatting(text) !== text
}

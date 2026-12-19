/**
 * Bold, italic and underline for plain-text posts: the social networks take no
 * markup, so the styled text is made of Unicode look-alike characters —
 * Mathematical Sans-Serif Bold (𝗯𝗼𝗹𝗱), Sans-Serif Italic (𝘪𝘵𝘢𝘭𝘪𝘤), both
 * together (𝙗𝙤𝙩𝙝), and a combining low line (U+0332) after each character for
 * an underline. Only A–Z, a–z (and 0–9 for bold) have such characters; anything
 * else keeps its plain form. Applying a style to a selection that already has it
 * everywhere takes it off again, so the same button toggles.
 *
 * The cost is honest: X counts each of these characters as two, and screen
 * readers read them letter by letter or not at all (the toolbar's tooltip says so).
 */

export type UnicodeStyle = "bold" | "italic" | "underline"

const UNDERLINE = 0x0332

/** First code point of each alphabet, upper and lower case. */
const ALPHABETS = {
  bold: { upper: 0x1d5d4, lower: 0x1d5ee },
  italic: { upper: 0x1d608, lower: 0x1d622 },
  boldItalic: { upper: 0x1d63c, lower: 0x1d656 },
} as const
/** Sans-Serif Bold digits; no italic digits exist, so italic keeps them plain. */
const BOLD_DIGIT_ZERO = 0x1d7ec

interface Glyph {
  /** The plain character (one code point, or any text that has no styled form). */
  base: string
  bold: boolean
  italic: boolean
  underline: boolean
}

const isLetter = (char: string) => /^[A-Za-z]$/.test(char)
const isDigit = (char: string) => /^[0-9]$/.test(char)

function decodeCodePoint(code: number): Omit<Glyph, "underline"> {
  for (const [name, alphabet] of Object.entries(ALPHABETS)) {
    for (const [start, first] of [[alphabet.upper, 65], [alphabet.lower, 97]] as const) {
      if (code >= start && code < start + 26) {
        return {
          base: String.fromCharCode(first + code - start),
          bold: name !== "italic",
          italic: name !== "bold",
        }
      }
    }
  }
  if (code >= BOLD_DIGIT_ZERO && code < BOLD_DIGIT_ZERO + 10) {
    return { base: String.fromCharCode(48 + code - BOLD_DIGIT_ZERO), bold: true, italic: false }
  }
  return { base: String.fromCodePoint(code), bold: false, italic: false }
}

function decode(text: string): Glyph[] {
  const glyphs: Glyph[] = []
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0
    if (code === UNDERLINE) {
      const last = glyphs[glyphs.length - 1]
      if (last) last.underline = true
      else glyphs.push({ base: char, bold: false, italic: false, underline: false })
      continue
    }
    glyphs.push({ ...decodeCodePoint(code), underline: false })
  }
  return glyphs
}

function encodeGlyph({ base, bold, italic, underline }: Glyph): string {
  let char = base
  if (isLetter(base) && (bold || italic)) {
    const alphabet = bold && italic ? ALPHABETS.boldItalic : bold ? ALPHABETS.bold : ALPHABETS.italic
    const upper = base <= "Z"
    char = String.fromCodePoint((upper ? alphabet.upper : alphabet.lower) + base.charCodeAt(0) - (upper ? 65 : 97))
  } else if (isDigit(base) && bold) {
    char = String.fromCodePoint(BOLD_DIGIT_ZERO + base.charCodeAt(0) - 48)
  }
  return underline && base !== "\n" ? char + String.fromCharCode(UNDERLINE) : char
}

/** The glyphs a style can change: letters (and digits for bold); every visible one for underline. */
function styleable(glyph: Glyph, style: UnicodeStyle): boolean {
  if (style === "underline") return glyph.base !== "\n"
  if (style === "bold") return isLetter(glyph.base) || isDigit(glyph.base)
  return isLetter(glyph.base)
}

/** Whether every character the style can change already has it (and there is one). */
export function hasStyle(text: string, style: UnicodeStyle): boolean {
  const glyphs = decode(text).filter((glyph) => styleable(glyph, style))
  return glyphs.length > 0 && glyphs.every((glyph) => glyph[style])
}

/** The text with `style` toggled: added everywhere, or taken off when it was already everywhere. */
export function toggleStyle(text: string, style: UnicodeStyle): string {
  const on = !hasStyle(text, style)
  return decode(text)
    .map((glyph) => encodeGlyph(styleable(glyph, style) ? { ...glyph, [style]: on } : glyph))
    .join("")
}

/** The text with every style taken off: the plain letters and digits back. */
export function plainText(text: string): string {
  return decode(text).map((glyph) => glyph.base).join("")
}

/** The UTF-16 length each glyph of `text` takes (a code point and its trailing underlines). */
function glyphLengths(text: string): number[] {
  const lengths: number[] = []
  for (const char of text) {
    if (char.codePointAt(0) === UNDERLINE && lengths.length > 0) lengths[lengths.length - 1] += char.length
    else lengths.push(char.length)
  }
  return lengths
}

/**
 * Toggle `style` on the selection `[start, end)` of `text` (UTF-16 offsets, as a
 * textarea reports them) and return the new text with the new selection around
 * the changed part. A combining underline right after the selection belongs to
 * its last character and moves with it. An empty selection changes nothing.
 * `caret` (an offset inside `[start, end]`) comes back mapped into the new text:
 * styled characters change length, so the same glyph boundary moves.
 */
export function toggleSelectionStyle(
  text: string,
  start: number,
  end: number,
  style: UnicodeStyle,
  caret?: number,
): { text: string; start: number; end: number; caret?: number } {
  if (end <= start) return { text, start, end, caret }
  let to = end
  while (text.charCodeAt(to) === UNDERLINE) to += 1
  const part = text.slice(start, to)
  const changed = toggleStyle(part, style)
  const result: { text: string; start: number; end: number; caret?: number } = {
    text: text.slice(0, start) + changed + text.slice(to),
    start,
    end: start + changed.length,
  }
  if (caret !== undefined) {
    // Glyphs wholly before the caret (one it splits counts as before), then
    // the same number of glyphs in the changed part.
    const offset = Math.min(Math.max(caret, start), to) - start
    const before = glyphLengths(part)
    let count = 0
    for (let at = 0; count < before.length && at < offset; count += 1) at += before[count]
    result.caret = start + glyphLengths(changed).slice(0, count).reduce((sum, n) => sum + n, 0)
  }
  return result
}

import { describe, expect, it } from "vitest"

import {
  FONT_STYLES,
  HOLES,
  LETTER_STYLES,
  MARK_STYLES,
  applyStyle,
  clearFormatting,
  hasFormatting,
  plainTokenSpans,
  styleRange,
  type FontStyleId,
} from "./unicodeFonts"

const UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
const LOWER = "abcdefghijklmnopqrstuvwxyz"
const DIGITS = "0123456789"
const ALL = `${UPPER} ${LOWER} ${DIGITS}`

/** The math block's reserved code points — each a hole a Letterlike letter fills. */
const RESERVED = [
  0x1d455, // italic h
  0x1d49d, 0x1d4a0, 0x1d4a1, 0x1d4a3, 0x1d4a4, 0x1d4a7, 0x1d4a8, 0x1d4ad, // script B E F H I L M R
  0x1d4ba, 0x1d4bc, 0x1d4c4, // script e g o
  0x1d506, 0x1d50b, 0x1d50c, 0x1d515, 0x1d51d, // fraktur C H I R Z
  0x1d53a, 0x1d53f, 0x1d545, 0x1d547, 0x1d548, 0x1d549, 0x1d551, // double-struck C H N P Q R Z
]

const codePoints = (s: string) => Array.from(s, (c) => c.codePointAt(0) ?? 0)

describe("applyStyle", () => {
  it.each(LETTER_STYLES)("%s styles every letter it has and emits no reserved or unassigned code point", (style) => {
    const out = applyStyle(ALL, style)
    expect(out).not.toBe(ALL)
    expect(codePoints(out).filter((cp) => RESERVED.includes(cp))).toEqual([])
    expect(out).not.toMatch(/\p{Cn}/u)
  })

  it("fills the letter holes with the Letterlike letters", () => {
    expect(applyStyle("h", "italic")).toBe("ℎ")
    expect(applyStyle("BEFHILMR", "script")).toBe("ℬℰℱℋℐℒℳℛ")
    expect(applyStyle("ego", "script")).toBe("ℯℊℴ")
    // Script C is assigned (U+1D49E), not a hole.
    expect(applyStyle("C", "script")).toBe("\u{1d49e}")
    expect(applyStyle("CHIRZ", "fraktur")).toBe("ℭℌℑℜℨ")
    expect(applyStyle("CHNPQRZ", "doubleStruck")).toBe("ℂℍℕℙℚℝℤ")
    for (const [style, holes] of Object.entries(HOLES)) {
      for (const [plain, filled] of Object.entries(holes ?? {})) {
        expect(applyStyle(plain, style as FontStyleId)).toBe(filled)
      }
    }
  })

  it("maps the regular letters by offset", () => {
    expect(applyStyle("Hello 2026", "bold")).toBe("𝐇𝐞𝐥𝐥𝐨 𝟐𝟎𝟐𝟔")
    expect(applyStyle("Hello", "sansBold")).toBe("𝗛𝗲𝗹𝗹𝗼")
    expect(applyStyle("Hello", "italic")).toBe("𝐻𝑒𝑙𝑙𝑜")
    expect(applyStyle("Hello 42", "monospace")).toBe("𝙷𝚎𝚕𝚕𝚘 𝟺𝟸")
    expect(applyStyle("Hello", "smallCaps")).toBe("Hᴇʟʟᴏ")
    expect(applyStyle("Ab 10", "circled")).toBe("Ⓐⓑ ①⓪")
    expect(applyStyle("Ab", "squared")).toBe("🄰🄱")
  })

  it("keeps digits plain where the style has none, and punctuation, accents, emoji and line breaks always", () => {
    expect(applyStyle("v2!", "italic")).toBe("𝑣2!")
    expect(applyStyle("café, привіт 🚀\nok", "bold")).toBe("𝐜𝐚𝐟é, привіт 🚀\n𝐨𝐤")
  })

  it("restyles already styled letters instead of stacking", () => {
    expect(applyStyle(applyStyle("Hi", "italic"), "bold")).toBe(applyStyle("Hi", "bold"))
    expect(applyStyle(applyStyle("ab", "strikethrough"), "strikethrough")).toBe("a̶b̶")
  })

  it("puts a mark after every character but a line break, and after a whole emoji", () => {
    expect(applyStyle("a b\nc", "strikethrough")).toBe("a̶ ̶b̶\nc̶")
    expect(applyStyle("ok", "underline")).toBe("o̲k̲")
    expect(applyStyle("👍🏽", "underline")).toBe("👍🏽̲")
  })

  it("a letter style keeps a mark, so bold and underline combine", () => {
    expect(applyStyle(applyStyle("ab", "underline"), "bold")).toBe("𝐚̲𝐛̲")
  })
})

describe("clearFormatting", () => {
  it.each(FONT_STYLES)("%s round-trips to the plain text", (style) => {
    const plain = `Hello World 2026 — ok!\n${LOWER} ${UPPER}`
    // Squared has capitals only, so it gives the text back in capitals.
    const expected = style === "squared" ? plain.replace(/[a-z]/g, (c) => c.toUpperCase()) : plain
    expect(clearFormatting(applyStyle(plain, style))).toBe(expected)
  })

  it("clears a mix of styles and marks in one pass, leaving other text alone", () => {
    const mixed = `${applyStyle("Bold", "bold")} ${applyStyle("line", "strikethrough")} ${applyStyle("x", "fraktur")} é 🚀`
    expect(clearFormatting(mixed)).toBe("Bold line x é 🚀")
    expect(hasFormatting(mixed)).toBe(true)
    expect(hasFormatting("plain é 🚀")).toBe(false)
  })
})

describe("links, mentions, hashtags and cashtags stay plain", () => {
  const tokens = (text: string) => plainTokenSpans(text).map(([a, b]) => text.slice(a, b))

  it("finds each kind as X reads it", () => {
    expect(tokens("Hi @bob see https://postory.io/x?a=1 #tips")).toEqual([
      "@bob",
      "https://postory.io/x?a=1",
      "#tips",
    ])
    expect(tokens("bare postory.io/blog, $AAPL and $tsla.b up, #café2026 ＃全角 ＠fw")).toEqual([
      "postory.io/blog",
      "$AAPL",
      "$tsla.b",
      "#café2026",
      "＃全角",
      "＠fw",
    ])
  })

  it("keeps an Instagram handle whole: inner dots, up to 30 characters, trailing punctuation outside", () => {
    expect(tokens("Hi @ann.lee #sun_set https://example.com/a.b")).toEqual([
      "@ann.lee",
      "#sun_set",
      "https://example.com/a.b",
    ])
    const long = "abcdefghij.klmnopqrst_uvwxyz123" // 31 characters: the 30th ends the handle
    expect(tokens(`by @${long}`)).toEqual([`@${long.slice(0, 30)}`])
    expect(tokens("thanks @ann.lee. And @bob_x, @c.d! (@e.f)")).toEqual(["@ann.lee", "@bob_x", "@c.d", "@e.f"])
    expect(tokens("@a..b")).toEqual(["@a"])
  })

  it.each(FONT_STYLES)("%s never changes whom a dotted or long handle names", (style) => {
    const handle = "@ann.lee_studio.official.2026xy" // 30 characters after @
    expect(handle.length).toBe(31)
    const out = applyStyle(`Hi ${handle}. Bye`, style)
    expect(out).toContain(`${handle}.`)
    // Copying a styled result and styling it again keeps the handle plain.
    expect(applyStyle(out, style)).toContain(handle)
  })

  it("leaves what X does not read as a token", () => {
    // An email, a number after #, a keycap, a price, a word glued to $ or #.
    expect(tokens("mail bob@site, #1 #️⃣ costs $5, a$b x#y and&#z, $TOOLONGX")).toEqual([])
  })

  it.each(LETTER_STYLES)("%s styles the words around them only", (style) => {
    const out = applyStyle("Hi @bob see https://postory.io/x?a=1 #tips $AAPL", style)
    const s = (part: string) => applyStyle(part, style)
    expect(out).toBe(`${s("Hi ")}@bob${s(" see ")}https://postory.io/x?a=1${s(" ")}#tips${s(" ")}$AAPL`)
  })

  it.each(MARK_STYLES)("%s leaves the whitespace beside a token unmarked", (style) => {
    const out = applyStyle("Hi @bob see https://postory.io/x?a=1 #tag https://postory.io end", style)
    const s = (part: string) => applyStyle(part, style)
    expect(out).toBe(`${s("Hi")} @bob ${s("see")} https://postory.io/x?a=1 #tag https://postory.io ${s("end")}`)
    // A word between two tokens keeps its marks; only the edge spaces go plain.
    expect(applyStyle("#a  mid\t@b", style)).toBe(`#a  ${s("mid")}\t@b`)
    // Restyling an old fully-marked text clears the marks on those spaces too.
    const old = [..."go #tag"].map((c) => c + "\u0332").join("")
    expect(applyStyle(old, "underline")).toBe(`${applyStyle("go", "underline")} #tag`)
  })

  it("makes a token styled by the old converter plain again, marks and all", () => {
    const old = `${applyStyle("go", "bold")} ${applyStyle("@bob", "bold")}${"\u0332"}`
    expect(applyStyle(old, "sansBold")).toBe(`${applyStyle("go", "sansBold")} @bob`)
    const underlined = [..."#tips"].map((c) => `${c}\u0332`).join("")
    expect(plainTokenSpans(`x ${underlined} y`)).toEqual([[2, 2 + underlined.length]])
  })

  it("a range cutting into a token takes the token whole and plain", () => {
    const text = `see ${applyStyle("#tips", "bold")} ok`
    const r = styleRange(text, "italic", 6, text.length)
    expect(r.text).toBe(`see #tips ${applyStyle("ok", "italic")}`)
    expect([r.start, r.end]).toEqual([4, r.text.length])
  })
})

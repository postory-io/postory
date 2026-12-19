import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { cardText } from "./linkCardText";

/** The code points a TrueType file maps (its Unicode cmap, formats 4 and 12). */
function mapped(path: string): Set<number> {
  const font = readFileSync(path);
  const out = new Set<number>();
  const tables = font.readUInt16BE(4);
  let cmap = 0;
  for (let i = 0; i < tables; i++) if (font.toString("latin1", 12 + i * 16, 16 + i * 16) === "cmap") cmap = font.readUInt32BE(20 + i * 16);
  for (let i = 0; i < font.readUInt16BE(cmap + 2); i++) {
    const at = cmap + font.readUInt32BE(cmap + 8 + i * 8);
    if (font.readUInt16BE(at) === 12) {
      for (let g = 0; g < font.readUInt32BE(at + 12); g++) {
        const from = font.readUInt32BE(at + 16 + g * 12);
        for (let c = from; c <= font.readUInt32BE(at + 20 + g * 12); c++) out.add(c);
      }
    } else if (font.readUInt16BE(at) === 4) {
      const segments = font.readUInt16BE(at + 6) / 2;
      for (let s = 0; s < segments; s++) {
        const end = font.readUInt16BE(at + 14 + s * 2);
        const start = font.readUInt16BE(at + 16 + segments * 2 + s * 2);
        for (let c = start; c <= end && c !== 0xffff; c++) out.add(c);
      }
    }
  }
  return out;
}

describe("cardText", () => {
  // A character the files lack is fetched from a third party by the renderer: none may pass.
  it("lets through only what both card fonts hold", () => {
    const fonts = ["manrope-800", "inter-500"].map((f) => mapped(join(process.cwd(), `public/fonts/cards/${f}.ttf`)));
    expect(fonts[0].size).toBeGreaterThan(400);
    const passed: number[] = [];
    for (let c = 0x21; c < 0x1ffff; c++) {
      if (c >= 0xd800 && c <= 0xdfff) continue;
      for (const drawn of cardText(String.fromCodePoint(c))) passed.push(drawn.codePointAt(0)!);
    }
    expect(passed.length).toBeGreaterThan(400);
    expect(passed.filter((c) => !fonts.every((f) => f.has(c))).map((c) => c.toString(16))).toEqual([]);
  });

  it("keeps a post's words and lines, without emoji or a link's scheme", () => {
    expect(cardText("Meet our new cortado ☕\n\nOrder: https://www.shop.com/x 🚀")).toBe("Meet our new cortado\nOrder: shop.com/x");
    expect(cardText("𝗕𝗼𝗹𝗱 start")).toBe("Bold start");
    expect(cardText("Тестовий пост із їжаком")).toBe("Тестовий пост із їжаком");
  });

  it("cuts at a word", () => {
    expect(cardText("one two three four five six", 15)).toBe("one two three…");
    expect(cardText("a".repeat(40), 10)).toBe(`${"a".repeat(10)}…`);
  });

  it("draws nothing of a script the fonts do not hold", () => {
    expect(cardText("新しい投稿をご覧ください OK")).toBe("");
    expect(cardText("🚀🚀")).toBe("");
    expect(cardText(null)).toBe("");
  });
});

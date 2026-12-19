/**
 * A user's own text as a shared link's card can draw it (`linkCard.tsx`).
 *
 * The card has two typefaces, `public/fonts/cards`: Latin and Cyrillic. The
 * renderer asks Google Fonts and an emoji CDN for any other character, and a
 * private draft's words never leave for a third party, so every character the
 * files lack is dropped here, before the renderer sees it. Text in another
 * script (Japanese, Arabic) is not drawn at all: the card shows the post's
 * picture and account instead of scraps.
 */

/** What both files in `public/fonts/cards` hold (`linkCardText.test.ts` reads it back from them). */
const DRAWN =
  /[ -~ -¬®-ēĖ-īĮ-ıĴ-ķĹ-ľŁ-ňŊ-ōŐ-žƒƠ-ơƯ-ưȘ-țəˆ-ˇ˚˜-˝Ѐ-џҐ-ґҮ-үҺ-һӨ-өẀ-ẅẞỲ-ỹ–-—‘-‚“-„†•…‹-›⁄₣₩-€₮₱₴₹-₺₽₿№™↑↓−]/;

const LETTER = /\p{L}/u;

/** One paragraph a line, at most `max` characters, cut at a word; "" when the card cannot draw it. */
export function cardText(text: string | null | undefined, max = 220): string {
  let letters = 0;
  let lost = 0;
  let drawn = "";
  // NFKC turns the "𝗯𝗼𝗹𝗱" letters of a font generator into plain ones; NFC joins a letter and its accent.
  for (const char of (text ?? "").replace(/https?:\/\/(www\.)?/g, "").normalize("NFC")) {
    const plain = char.codePointAt(0)! >= 0x1d400 && char.codePointAt(0)! <= 0x1d7ff ? char.normalize("NFKC") : char;
    const isLetter = LETTER.test(plain);
    if (isLetter) letters++;
    if (plain === "\n" || DRAWN.test(plain)) drawn += plain;
    else if (isLetter) lost++;
  }
  if (lost > letters * 0.1) return "";
  const lines = drawn.split("\n").map((line) => line.replace(/\s+/g, " ").trim()).filter(Boolean);
  const whole = lines.join("\n");
  if (whole.length <= max) return whole;
  const cut = whole.slice(0, max);
  const end = cut.search(/\s\S*$/);
  return `${(end > max * 0.6 ? cut.slice(0, end) : cut).replace(/[\s.,;:!?–—-]+$/, "")}…`;
}

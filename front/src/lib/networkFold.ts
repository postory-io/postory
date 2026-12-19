/**
 * Where a network's feed folds a long post behind its own "Show more", so a
 * preview shows the post as the timeline will.
 *
 * - **X** — a long post (Premium, over 280 weighted characters) shows in the
 *   timeline cut near 280 with "…" and "Show more"; up to 280 it shows whole.
 *   X publishes no exact cut-off: we cut at 280 weighted (`postLength.ts`), at
 *   the last word break when one is close, never inside a link.
 * - **Threads** (500 code points) and **Bluesky** (300 graphemes) show a post
 *   whole in the feed: no fold.
 */
import { xWeightedLength, xWeightedPrefix } from "@/lib/postLength"

export const X_TIMELINE_FOLD = 280
/** How far back a cut may move to land on a word break. */
const WORD_BREAK_WINDOW = 40

/** The text the feed shows before its "Show more", or null when it shows it all. */
export function networkFold(platform: string | null | undefined, text: string): string | null {
  if (platform !== "x" || xWeightedLength(text) <= X_TIMELINE_FOLD) return null
  let cut = xWeightedPrefix(text, X_TIMELINE_FOLD)
  const lastBreak = cut.search(/\s\S*$/)
  if (lastBreak > 0 && cut.length - lastBreak <= WORD_BREAK_WINDOW) cut = cut.slice(0, lastBreak)
  // The feed adds its own "…": no "rest.…" when the cut lands on a full stop.
  return cut.replace(/[\s.…]+$/u, "")
}

/** Where a media-first feed (Instagram) folds a caption behind "… more": about 125 characters or 2 lines. */
export const CAPTION_FOLD_CHARS = 125
const CAPTION_FOLD_LINES = 2

/** Cut `text` to `lines` lines and about `chars` characters, at a word; null when it all shows. */
function foldAt(text: string, chars: number, lines: number): string | null {
  const rows = text.split("\n")
  let cut = rows.length > lines ? rows.slice(0, lines).join("\n") : text
  if (cut.length > chars) {
    cut = cut.slice(0, chars)
    const lastBreak = cut.search(/\s\S*$/)
    if (lastBreak > chars - 25) cut = cut.slice(0, lastBreak)
  }
  return cut.length < text.length ? cut.replace(/\s+$/u, "") : null
}

/** The caption as the feed shows it before "… more", or null when it shows it all. */
export function captionFold(text: string): string | null {
  return foldAt(text, CAPTION_FOLD_CHARS, CAPTION_FOLD_LINES)
}

/**
 * The text a text-first feed shows before its own "…more" / "See more", or null:
 * LinkedIn's feed shows about three lines (~210 characters on the web), Facebook's
 * about five (~400). Measured by eye on both web feeds, 11-24; not an exact cut.
 */
export function feedFold(platform: "linkedin" | "facebook", text: string): string | null {
  return platform === "linkedin" ? foldAt(text, 210, 3) : foldAt(text, 400, 5)
}

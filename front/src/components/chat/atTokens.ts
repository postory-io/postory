/**
 * `@slug` in a text: the one token rule for elements and connectors. The server reads the
 * same rule (`back/app/services/at_tokens.py`; both sides run `atTokenCases.json`): `@` at the text's
 * start, after whitespace, or after an opening bracket or a quote mark (`me@notion.so` is text); then a
 * slug, a Latin letter first; nothing glued after it that makes it a longer word. Which slugs mean
 * something is the caller's: an element of the user's first, else a connector; `$` is no sigil.
 */
import type { TextQuery } from "@/components/skills/textMenuQuery"

/** What may stand right before `@` besides whitespace (at_tokens.py OPENERS). */
export const OPENERS = "(\\[{<\"'`«‹“‘„‚"
// No lookbehind: Safari < 16.4 cannot parse one (scripts/check-no-lookbehind.mjs); the lead is group 1.
export const AT_TOKEN = new RegExp(
  `(^|[\\s${OPENERS}])@([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)(?![\\p{L}\\p{N}\\p{M}_]|-[A-Za-z0-9])`,
  "gu",
)
/** The `@` query before the caret: `@` alone, or a letter (any alphabet: a name's word is searched too) and more. */
const QUERY_BEFORE_CARET = new RegExp(`(?:^|[\\s${OPENERS}])@(\\p{L}[\\p{L}\\p{M}\\p{N}-]{0,79})?$`, "u")

/** Each `@slug` in `text`, named or not: where its `@` is and its slug, lowercase. */
export function atTokens(text: string): Array<{ start: number; slug: string }> {
  if (!text.includes("@")) return []
  return [...text.matchAll(AT_TOKEN)].map((m) => ({ start: m.index + m[1].length, slug: m[2].toLowerCase() }))
}

/** The `@query` ending at `caret`, or null (`me@` is none). `letter`: `@` alone is none either. */
export function atQueryAt(value: string, caret: number, options?: { letter?: boolean }): TextQuery | null {
  const match = QUERY_BEFORE_CARET.exec(value.slice(0, caret))
  if (!match || (options?.letter && !match[1])) return null
  const query = match[1] ?? ""
  return { start: caret - query.length - 1, end: caret, query }
}

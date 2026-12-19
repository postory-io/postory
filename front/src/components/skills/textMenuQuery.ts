/** What a composer's text menu (`/` skills, `@` elements and connectors) is opened on, and the text edits a pick or a panel tile makes. */

export interface TextQuery {
  /** Index of the trigger (`/`, `@`). */
  start: number
  /** The caret: the end of the query. */
  end: number
  /** The text after the trigger. */
  query: string
}

/** The query replaced by the picked `token` and one space (a space after it is reused), the caret after them. */
export function replaceQuery(value: string, at: TextQuery, token: string): { value: string; caret: number } {
  const before = `${value.slice(0, at.start)}${token} `
  return { value: before + value.slice(at.end).replace(/^ /, ""), caret: before.length }
}

/** `value` with `token ` added at its end, after one space. */
export function addToken(value: string, token: string): string {
  const head = value.replace(/[ \t]+$/, "")
  return `${head}${head && !head.endsWith("\n") ? " " : ""}${token} `
}

const isBlank = (ch: string | undefined) => ch === " " || ch === "\t"

/** `value` without the tokens at `starts` (each a trigger and `slug`), with one separator beside each. */
export function cutTokens(value: string, starts: number[], slug: string): string {
  let rest = value
  for (const at of [...starts].reverse()) {
    let start = at
    let end = at + 1 + slug.length
    if (isBlank(rest[end])) end += 1
    else if (isBlank(rest[start - 1])) start -= 1
    rest = rest.slice(0, start) + rest.slice(end)
  }
  return rest
}

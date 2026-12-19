/**
 * Where two versions of a tool's text differ, so a review shows the change and not two walls of text:
 * a description by its common start and end cut to a little context, a JSON
 * text line by line.
 */

/** Words of context kept on each side of a description's change. */
const CONTEXT_WORDS = 8

export interface TextPart {
  text: string
  /** The part that differs between the two versions. */
  changed: boolean
  /** Unchanged lines left out ("…"). */
  gap?: boolean
}

/** One version of a description: "…" + context, the changed words, context + "…". */
export function descriptionChange(before: string, after: string): { before: TextPart[]; after: TextPart[] } {
  const a = before.split(/(\s+)/)
  const b = after.split(/(\s+)/)
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start++
  let end = 0
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++
  const side = (words: string[]): TextPart[] => {
    const headFrom = Math.max(0, start - CONTEXT_WORDS * 2)
    const tailTo = Math.min(words.length, words.length - end + CONTEXT_WORDS * 2)
    const parts: TextPart[] = []
    const head = (headFrom > 0 ? "…" : "") + words.slice(headFrom, start).join("")
    if (head) parts.push({ text: head, changed: false })
    const middle = words.slice(start, words.length - end).join("")
    if (middle) parts.push({ text: middle, changed: true })
    const tail = words.slice(words.length - end, tailTo).join("") + (tailTo < words.length ? "…" : "")
    if (tail) parts.push({ text: tail, changed: false })
    return parts
  }
  return { before: side(a), after: side(b) }
}

/** Lines of context kept around a JSON text's changed lines; a longer unchanged run reads "…". */
const CONTEXT_LINES = 2

/** Each side's line matched to the other's (its index there, or -1 when the other lacks it), by their longest common subsequence. */
function matchLines(a: string[], b: string[]): [number[], number[]] {
  const n = a.length
  const m = b.length
  const lcs: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0))
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1])
    }
  }
  const inB = new Array<number>(n).fill(-1)
  const inA = new Array<number>(m).fill(-1)
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (a[i] === b[j]) { inB[i] = j; inA[j] = i; i++; j++ }
    else if (lcs[i + 1][j] >= lcs[i][j + 1]) i++
    else j++
  }
  return [inB, inA]
}

/**
 * One side's changed lines and their context: a line is kept when a change is near it on this side,
 * or near its match on the other (so a pure addition still shows where it went in the approved text).
 */
function aroundChanges(lines: string[], match: number[], otherMatch: number[]): TextPart[] {
  const changed = match.map((j) => j < 0)
  const otherChanged = otherMatch.map((i) => i < 0)
  if (!changed.some(Boolean) && !otherChanged.some(Boolean)) return lines.map((text) => ({ text, changed: false }))
  const nearIn = (flags: boolean[], at: number) =>
    flags.slice(Math.max(0, at - CONTEXT_LINES), at + CONTEXT_LINES + 1).some(Boolean)
  const parts: TextPart[] = []
  lines.forEach((text, i) => {
    if (nearIn(changed, i) || (match[i] >= 0 && nearIn(otherChanged, match[i]))) parts.push({ text, changed: changed[i] })
    else if (!parts.length || !parts[parts.length - 1].gap) parts.push({ text: "…", changed: false, gap: true })
  })
  return parts
}

/** One version of a JSON text: the lines the other version lacks, marked, with a little context. */
export function jsonLineChange(before: string, after: string): { before: TextPart[]; after: TextPart[] } {
  const a = before.split("\n")
  const b = after.split("\n")
  const [aInB, bInA] = matchLines(a, b)
  return { before: aroundChanges(a, aInB, bInA), after: aroundChanges(b, bInA, aInB) }
}

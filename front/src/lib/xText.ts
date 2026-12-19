/**
 * How X's web timeline draws a post's text: which spans turn blue, how a link
 * is shortened, and where a long post is cut for "Show more". Pure functions,
 * no DOM.
 *
 * The cut, read on x.com's web timeline (desktop, 1280px; 7 long
 * posts whose timeline text was 277–280 characters, then their permalinks): a
 * post over 280 is cut to the longest whole-word start that fits in 280, the
 * trailing space dropped, no "…" added, line breaks kept; "Show more" (a blue
 * #1D9BF0 button) starts on its own line under the text. There is no line clamp:
 * short posts with 9–17 line breaks showed whole. The permalink shows the full
 * text. Not measured: posts with links or CJK at the cut — the cut here weighs
 * them as X counts them (a link 23, CJK 2).
 */
import { X_URL_WEIGHT, xWeightedLength } from "@/lib/postLength"
import { xEntitySpans, type XEntityKind } from "@/lib/unicodeFonts"

/** X's weighted length after which the timeline cuts a post and shows "Show more". */
export const X_SHOW_MORE_AT = 280

export interface TextSegment {
  text: string
  /** Set on a span X turns blue. */
  kind?: XEntityKind
}

/** A link as X prints it: no scheme, no `www.`, cut with "…" past X's display length. */
export function displayUrl(url: string): string {
  const bare = url.replace(/^https?:\/\//i, "").replace(/^www\./i, "")
  return bare.length > 26 ? `${bare.slice(0, 25)}…` : bare
}

/** `text` as X draws it: plain runs and blue entity runs, links shortened. */
export function segments(text: string): TextSegment[] {
  const out: TextSegment[] = []
  let pos = 0
  for (const { start, end, kind } of xEntitySpans(text)) {
    if (start > pos) out.push({ text: text.slice(pos, start) })
    const raw = text.slice(start, end)
    out.push({ text: kind === "link" ? displayUrl(raw) : raw, kind })
    pos = end
  }
  if (pos < text.length) out.push({ text: text.slice(pos) })
  return out
}

/**
 * Where X cuts `text` on the timeline: the text it shows before "Show more"
 * (the longest whole-word start within 280, see the header), or null when it
 * shows the whole post. A first word longer than the cut is cut inside it.
 */
export function timelineCut(text: string): string | null {
  const trimmed = text.replace(/\s+$/, "")
  if (xWeightedLength(trimmed) <= X_SHOW_MORE_AT) return null
  // Walk code points (keeping a link whole) until the weight passes the cut.
  const links = xEntitySpans(trimmed).filter((s) => s.kind === "link")
  let end = 0
  let weight = 0
  while (end < trimmed.length) {
    const link = links.find((l) => l.start === end)
    const next = link ? link.end : end + (trimmed.codePointAt(end)! > 0xffff ? 2 : 1)
    const w = link ? X_URL_WEIGHT : xWeightedLength(trimmed.slice(end, next))
    if (weight + w > X_SHOW_MORE_AT) break
    weight += w
    end = next
  }
  // Back to the last whole word, unless the cut already falls on a space.
  if (!/\s/u.test(trimmed[end] ?? "")) {
    const lastSpace = Math.max(trimmed.lastIndexOf(" ", end - 1), trimmed.lastIndexOf("\n", end - 1))
    if (lastSpace > 0) end = lastSpace
  }
  return trimmed.slice(0, end).replace(/\s+$/, "")
}

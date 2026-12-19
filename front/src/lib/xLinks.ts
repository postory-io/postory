/** X URL recognition shared with character counting and publication pricing. */
import { xLinkSpans } from "@/lib/postLength"

export function containsLink(text: string | null | undefined): boolean {
  return !!text && xLinkSpans(text).length > 0
}

/** Each target's effective root; later parts and comments do not add a fee. */
export function xLinkInMain(
  ids: readonly string[],
  connectors: readonly { id: string; platform: string | null }[],
  firstPartFor: (id: string) => string | null | undefined,
): boolean {
  return ids.some((id) => connectors.find((c) => c.id === id)?.platform === "x" && containsLink(firstPartFor(id)))
}

export function extractLinks(text: string | null | undefined): string[] {
  return text ? xLinkSpans(text).map(([start, end]) => text.slice(start, end)) : []
}

/** Remove recognized spans only, preserving emails and adjacent punctuation. */
export function stripLinks(text: string | null | undefined): string {
  if (!text) return ""
  let result = text
  for (const [start, end] of xLinkSpans(text).reverse()) {
    result = result.slice(0, start) + result.slice(end)
  }
  return result.replace(/[ \t]{2,}/g, " ").replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim()
}

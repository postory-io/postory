/** A post's destination as its network names it: the link's host, no "www."; null for none. */
export function linkDomain(link: unknown): string | null {
  if (typeof link !== "string" || !link) return null
  try {
    return new URL(link).hostname.replace(/^www\./, "")
  } catch {
    return null
  }
}

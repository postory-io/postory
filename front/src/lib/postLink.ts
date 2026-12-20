/**
 * The one address a pasted text is, when it may name a post here: this page's own host, with the Calendar's `focus`
 * or a preview link's `/p/<token>`. Whose post it is, and whether there is one, is the server's to say
 * (`GET /api/posts/resolve-link`). Null for words, several lines or any other address.
 */
export function pastedPostLink(text: string, origin: string = window.location.origin): string | null {
  const value = text.trim()
  if (!value || /\s/.test(value)) return null
  let url: URL
  try {
    url = new URL(value)
  } catch {
    return null
  }
  if (url.origin !== origin) return null
  return url.searchParams.has("focus") || /\/p\/[^/]+\/?$/.test(url.pathname) ? value : null
}

/**
 * "X, Threads and Bluesky" in the page's language, the same characters on the server and in every
 * browser: Safari wraps each item of an Arabic or Hebrew list in invisible direction marks
 * (U+2068 … U+2069) and Node does not, so a page rendered on both failed to hydrate there.
 */
export function formatList(locale: string, items: readonly string[], options?: Intl.ListFormatOptions): string {
  return new Intl.ListFormat(locale, options).format(items).replace(/[\u2068\u2069]/g, "");
}

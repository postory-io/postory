import type { IntlShape } from "react-intl"

/**
 * A translation target's name in the UI language. The backend sends
 * `referenceData.translations[]` with an English `name` and an ISO 639-1 `slug`;
 * the name stays what the chat sends the agent, this is only what we show.
 * English keeps the backend's name as is (CLDR would rename some, e.g. "Bangla").
 */
export function languageDisplayName(
  intl: Pick<IntlShape, "formatDisplayName" | "locale">,
  slug: string,
  fallback: string,
  /** Inside a sentence: CLDR's own case ("…"), not a label's capital. */
  { midSentence = false }: { midSentence?: boolean } = {},
): string {
  if (intl.locale.toLowerCase().startsWith("en")) return fallback
  try {
    const name = intl.formatDisplayName(slug, { type: "language" })
    if (typeof name !== "string" || !name || name.toLowerCase() === slug.toLowerCase()) return fallback
    if (midSentence) return name
    return name.charAt(0).toLocaleUpperCase(intl.locale) + name.slice(1)
  } catch {
    return fallback
  }
}

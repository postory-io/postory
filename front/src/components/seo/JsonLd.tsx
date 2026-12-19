import { DEFAULT_LOCALE } from "@/lib/i18n/config";
import { localizeUrl } from "@/lib/i18n/metadata";
import { siteText } from "@/lib/i18n/server";

interface JsonLdProps {
  data: Record<string, unknown> | Record<string, unknown>[];
}

/** schema.org types that are a text in some language, so they say which one. */
const TEXT_TYPES = new Set(["WebPage", "WebSite", "WebApplication", "SoftwareApplication", "FAQPage", "HowTo", "AboutPage", "ContactPage", "CollectionPage"]);

/** The page's URLs in its language. `@id` names a thing, the same one in every language. */
function localizeNode(value: unknown, url: (u: string) => string, language: string): unknown {
  if (typeof value === "string") return url(value);
  if (Array.isArray(value)) return value.map((v) => localizeNode(v, url, language));
  if (!value || typeof value !== "object") return value;
  const entries = Object.entries(value).map(([k, v]) => [k, k === "@id" || k === "sameAs" ? v : localizeNode(v, url, language)]);
  const type = (value as Record<string, unknown>)["@type"];
  return Object.fromEntries(typeof type === "string" && TEXT_TYPES.has(type) ? [...entries, ["inLanguage", language]] : entries);
}

/** A `text` given in parts (a line, a link's label, its URL), each translated by itself, as one string. */
function joinText(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(joinText);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, k === "text" && Array.isArray(v) ? v.join("") : joinText(v)]));
}

/**
 * Structured data, in the page's language: its lines come from the same dictionary as
 * the page's visible text, so a page passes the English data and both stay one.
 */
export async function JsonLd({ data }: JsonLdProps) {
  const { locale, headTx } = await siteText();
  const own = joinText(locale === DEFAULT_LOCALE ? data : localizeNode(headTx(data), (u) => localizeUrl(u, locale), locale)) as JsonLdProps["data"];
  const jsonLd = Array.isArray(own)
    ? { "@context": "https://schema.org", "@graph": own }
    : { "@context": "https://schema.org", ...own };

  // Escape `<` so a stray `</script>` inside string values can't break out of
  // the inline script block. `<` is a valid JSON string escape, so the
  // parsed JSON-LD payload is unchanged.
  const safeJson = JSON.stringify(jsonLd).replace(/</g, "\\u003c");

  return (
    <script
      type="application/ld+json"
      dangerouslySetInnerHTML={{ __html: safeJson }}
    />
  );
}

import type { Metadata } from "next";

import { SITE_URL as SITE } from "@/edition/site";

import { DEFAULT_LOCALE, LOCALES, OG_LOCALES, type Locale } from "./config";
import { isTranslatedPath, localizeHref } from "./routes";
import { siteLocale, siteTextIn } from "./server";

/** Every language's URL of a page for `<link rel="alternate" hreflang>`; English is also the `x-default`. */
export function languageAlternates(path: string, origin = ""): Record<string, string> {
  return {
    ...Object.fromEntries(LOCALES.map((l) => [l, `${origin}${localizeHref(path, l)}`])),
    "x-default": `${origin}${localizeHref(path, DEFAULT_LOCALE)}`,
  };
}

/** `https://postory.io/pricing` in this language; another site's URL, a file and an anchored id stay. */
export function localizeUrl(url: string, locale: Locale): string {
  if (url !== SITE && !url.startsWith(`${SITE}/`)) return url;
  const localized = localizeHref(url.slice(SITE.length) || "/", locale);
  return localized === "/" ? url : `${SITE}${localized}`;
}

/** The share card's words are drawn in English: in another language its `alt` is the page's own share title. */
function cardsIn<T extends NonNullable<Metadata["openGraph"]> | NonNullable<Metadata["twitter"]>>(share: T, locale: Locale): T {
  if (locale === DEFAULT_LOCALE || !Array.isArray(share.images)) return share;
  const alt = typeof share.title === "string" ? share.title : undefined;
  return { ...share, images: share.images.map((image) => (typeof image === "object" && "url" in image ? { ...image, alt: alt ?? image.alt } : image)) };
}

/**
 * A translated page's `<head>`: its own canonical, the links to its other languages,
 * and its title, description and share text in its language. An English-only page comes
 * back as it was.
 */
export async function metadataIn(metadata: Metadata, locale: Locale): Promise<Metadata> {
  const path = metadata.alternates?.canonical;
  if (typeof path !== "string" || !isTranslatedPath(path)) return metadata;
  const { headTx } = await siteTextIn(locale);
  const { openGraph, twitter } = metadata;
  return {
    ...metadata,
    title: headTx(metadata.title),
    description: headTx(metadata.description),
    alternates: { ...metadata.alternates, canonical: localizeHref(path, locale), languages: languageAlternates(path) },
    ...(openGraph
      ? {
          openGraph: {
            ...cardsIn(headTx(openGraph), locale),
            locale: OG_LOCALES[locale],
            alternateLocale: LOCALES.filter((l) => l !== locale).map((l) => OG_LOCALES[l]),
            url: typeof openGraph.url === "string" && openGraph.url.startsWith("/") ? localizeHref(openGraph.url, locale) : localizeUrl(String(openGraph.url ?? `${SITE}${path}`), locale),
          },
        }
      : {}),
    ...(twitter ? { twitter: cardsIn(headTx(twitter), locale) } : {}),
  };
}

/** `export const generateMetadata = pageMetadata({ … })` — a public page's head in every language. */
export function pageMetadata(metadata: Metadata): () => Promise<Metadata> {
  return async () => metadataIn(metadata, await siteLocale());
}

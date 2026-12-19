import type { Metadata } from "next";

import { SITE_URL as SITE } from "@/edition/site";
import drawn from "@/lib/shareCards.json";

/**
 * A public page's share card (og:image / twitter:image).
 *
 * The cards are drawn by `front/scripts/og-cards` (`cards.tsx` says what each
 * one shows, its words read from the page's own code) into `public/og/`, and
 * `shareCards.json` (`cards`) names each route's file. A page never names a card:
 * `sharePreview` finds it by the page's URL. `/*.jpg` is cached immutable for a
 * year, so a file name carries its content's hash.
 *
 * Why every page goes through `sharePreview`: Next merges metadata SHALLOWLY.
 * A page that declares its own `openGraph` (or `twitter`) replaces the
 * inherited object whole, and the root `opengraph-image.tsx` card goes with
 * it — /pricing, /about and every /alternatives page served no og:image at all
 * that way. `test/seo/shareCards.test.ts` fails any page that declares either
 * without one; `test/seo/shareCardsFresh.test.ts` any card older than its page.
 */

const CARDS: Record<string, { file: string; alt: string }> = drawn.cards;

export const SHARE_CARD_SIZE = { width: 1200, height: 630 } as const;

/** The route's card; a route with none takes its nearest parent's (/docs/api/quickstart: /docs/api), at last the home page's; null where none is drawn (the open edition). */
function cardOf(route: string): { file: string; image: string; alt: string } | null {
  let at = route;
  while (at && !CARDS[at]) at = at.slice(0, at.lastIndexOf("/"));
  const card = CARDS[at || "/"];
  if (!card) return null;
  const { file, alt } = card;
  return { file, image: `${SITE}/${file}`, alt };
}

/** The same for a page whose card is always drawn: a public page. */
export const shareCard = (route: string) => cardOf(route)!;

export function sharePreview({
  title,
  description,
  url,
  image,
  alt,
}: {
  title: string;
  description: string;
  /** Absolute page URL; the page's card is the one drawn for its path. */
  url: string;
  /** Another picture than the route's own card, absolute, with its `alt`; null: the segment's own `opengraph-image.tsx`
   *  draws it, which Next adds only where the metadata names none. */
  image?: string | null;
  alt?: string;
}): Pick<Metadata, "openGraph" | "twitter"> {
  const card = cardOf(new URL(url).pathname);
  const drawnUrl = image ?? card?.image;
  const picture = image !== null && drawnUrl !== undefined && { url: drawnUrl, alt: alt ?? card?.alt };
  return {
    openGraph: {
      title,
      description,
      url,
      siteName: "Postory",
      locale: "en_US",
      type: "website",
      ...(picture && { images: [{ ...picture, ...SHARE_CARD_SIZE }] }),
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      ...(picture && { images: [picture] }),
    },
  };
}

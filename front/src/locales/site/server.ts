import type { Locale } from "@/lib/i18n/config";
import type { SiteDictionary } from "@/lib/i18n/siteText";

/** The lines of the public site in one language. This edition has no public site, so it has none. */
export async function loadSiteLines(_locale: Exclude<Locale, "en">): Promise<SiteDictionary> {
  return {};
}

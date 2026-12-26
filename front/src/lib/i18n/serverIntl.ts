import { createIntl, type IntlShape } from "react-intl/server";

import { DEFAULT_LOCALE, intlLocale } from "./config";
import { loadMessages } from "./loadClientText";
import { siteLocale } from "./server";
import enMessages from "@/locales/en.json";

/** The app's catalogue in the page's language, for a SERVER component's metadata. */
export async function serverIntl(): Promise<IntlShape> {
  const locale = await siteLocale();
  const messages = locale === DEFAULT_LOCALE ? enMessages : { ...enMessages, ...(await loadMessages(locale)) };
  return createIntl({ locale: intlLocale(locale), defaultLocale: DEFAULT_LOCALE, messages });
}

import { createIntl, type IntlShape } from "react-intl/server";

import { DEFAULT_LOCALE, intlLocale } from "./config";
import { ENGLISH_MESSAGES, loadMessages } from "./loadClientText";
import { siteLocale } from "./server";

/** The app's catalogue in the page's language, for a SERVER component's metadata. */
export async function serverIntl(): Promise<IntlShape> {
  const locale = await siteLocale();
  const messages = locale === DEFAULT_LOCALE ? ENGLISH_MESSAGES : await loadMessages(locale);
  return createIntl({ locale: intlLocale(locale), defaultLocale: DEFAULT_LOCALE, messages });
}

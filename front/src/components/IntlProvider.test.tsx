import { act, render, screen } from "@testing-library/react";
import { FormattedMessage } from "react-intl";
import { expect, it, vi } from "vitest";

import { IntlProvider } from "@/components/IntlProvider";
import { LOCALE_COOKIE } from "@/lib/i18n/config";
import { writeLocaleCookie } from "@/lib/i18n/localeCookie";
import { setPathname } from "@/test/setup";

const label = <FormattedMessage id="language.title" defaultMessage="Language" />;

it("draws the page in the language it is given", async () => {
  setPathname("/calendar");
  // The server drew it in Spanish by the reader's cookie. With none, the browser's own language
  // (jsdom's en-US) would win a moment later, and the Spanish frame was only caught on a fast run.
  writeLocaleCookie("es");
  await act(async () => void render(<IntlProvider locale="es">{label}</IntlProvider>));
  expect(await screen.findByText("Idioma")).toBeInTheDocument();
});

it("an English-only page's header and footer follow the reader's saved language", async () => {
  setPathname("/blog/some-post");
  writeLocaleCookie("es");
  render(<IntlProvider>{label}</IntlProvider>);
  expect(await screen.findByText("Idioma")).toBeInTheDocument();
});

it("a browser that keeps no cookie gets its own language", async () => {
  setPathname("/calendar");
  document.cookie = `${LOCALE_COOKIE}=; Max-Age=0; Path=/`;
  vi.spyOn(navigator, "languages", "get").mockReturnValue(["sv-SE", "es-MX"]);
  render(<IntlProvider>{label}</IntlProvider>);
  expect(await screen.findByText("Idioma")).toBeInTheDocument();
});

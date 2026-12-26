/** The app's text over the light English every page carries. */
import { act, render, screen, waitFor } from "@testing-library/react";
import { useIntl } from "react-intl";
import { expect, it, vi } from "vitest";

import { IntlProvider } from "@/components/IntlProvider";
import type { Locale } from "@/lib/i18n/config";
import { PUBLIC_ENGLISH } from "@/lib/i18n/loadClientText";
import { writeLocaleCookie } from "@/lib/i18n/localeCookie";
import de from "@/locales/de.json";
import en from "@/locales/en.json";
import { setPathname } from "@/test/setup";

import { AppText } from "./AppText";

/** A line only the app draws: no public page's file names it. */
const APP_ONLY = Object.keys(en).find((key) => !(key in PUBLIC_ENGLISH) && !en[key as keyof typeof en].includes("{") && !en[key as keyof typeof en].includes("<") && key in de) as keyof typeof de & keyof typeof en;

/** Every text drawn, first frame included. */
function Line({ seen }: { seen: string[] }) {
  const text = useIntl().formatMessage({ id: APP_ONLY });
  seen.push(text);
  return <p>{text}</p>;
}

async function open(locale: Locale) {
  setPathname("/calendar");
  writeLocaleCookie(locale);
  // The root's line stands outside AppText: its first frame has no words for an app key, and says so.
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  const app: string[] = [];
  const root: string[] = [];
  await act(async () =>
    void render(
      <IntlProvider locale={locale}>
        <AppText>
          <Line seen={app} />
        </AppText>
        <Line seen={root} />
      </IntlProvider>,
    ),
  );
  // Another language's file is imported on demand: nothing is drawn until it is in.
  await waitFor(() => expect(app.length).toBeGreaterThan(0));
  return { app, root };
}

it("the light English is a part of the whole, word for word", () => {
  const light = Object.keys(PUBLIC_ENGLISH);
  expect(light.length).toBeLessThan(Object.keys(en).length / 2);
  expect(light.filter((key) => PUBLIC_ENGLISH[key] !== en[key as keyof typeof en])).toEqual([]);
});

it.each(["en", "de"] as const)("%s: an app page never draws an id, not even in its first frame", async (locale) => {
  const { app } = await open(locale);
  const words = (locale === "en" ? en : de)[APP_ONLY];
  expect(new Set(app)).toEqual(new Set([words]));
});

it("the root's own toasts and dialogs get the app's English once an app page is open", async () => {
  const { root } = await open("en");
  expect(root.at(-1)).toBe(en[APP_ONLY]);
  expect(screen.getAllByText(en[APP_ONLY])).toHaveLength(2);
});

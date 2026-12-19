/**
 * The i18n runtime, end to end: the REAL react-intl, the REAL catalogues, the
 * REAL ICU formatter.
 *
 * The whole FE test strategy leans on one react-intl behaviour — a key missing
 * from the catalogue renders its `defaultMessage` silently while `locale ===
 * defaultLocale`, and reports an error otherwise. If that ever changes, every
 * component suite in the repo starts rendering raw ids or throwing, so it is
 * pinned here rather than assumed.
 *
 * Written with `createElement` instead of JSX because this file is `.ts`; the
 * probe is deliberately a bare `<FormattedMessage>` so the assertions are about
 * the i18n runtime and not about somebody's component.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { cleanup, render, screen } from "@testing-library/react";
import { parse, TYPE, type MessageFormatElement } from "@formatjs/icu-messageformat-parser";
import IntlMessageFormat from "intl-messageformat";
import { createElement, type ReactElement } from "react";
import { FormattedMessage, IntlProvider } from "react-intl";
import { beforeAll, describe, expect, it } from "vitest";

import { renderWithProviders } from "@/test/render";

const LOCALES = resolve(dirname(fileURLToPath(import.meta.url)), "../../locales");
const en = JSON.parse(readFileSync(resolve(LOCALES, "en.json"), "utf8")) as Record<string, string>;

type Values = Record<string, string | number | Date | ((chunks: unknown[]) => string)>;

/** A bare probe: id + defaultMessage + values, nothing else in the tree. */
const probe = (id: string, defaultMessage?: string, values?: Values): ReactElement =>
  createElement(FormattedMessage, { id, defaultMessage, values });

/** The probe under a provider whose onError we control (renderWithProviders throws). */
function renderWithLocale(
  ui: ReactElement,
  locale: string,
  messages: Record<string, string>,
  onError: (code: string) => void,
) {
  return render(
    createElement(
      IntlProvider,
      { locale, defaultLocale: "en", messages, onError: (err) => onError(err.code) },
      ui,
    ),
  );
}

/**
 * The first React render in a file pays once for jsdom, react-dom and the Intl
 * caches — seconds inside the container. Spend it in a hook so it is not charged
 * to whichever test happens to run first.
 */
beforeAll(() => {
  render(createElement("div", null, "warm-up"));
  cleanup();
}, 60_000);

describe("ICU plural rendering through the real catalogue", () => {
  it("picks a different plural branch for 0, 1 and 5", () => {
    const render1 = renderWithProviders(probe("media_library.add", undefined, { count: 1 }));
    expect(screen.getByText("Add 1 file")).toBeInTheDocument();
    render1.unmount();

    const renderMany = renderWithProviders(probe("media_library.add", undefined, { count: 5 }));
    expect(screen.getByText("Add 5 files")).toBeInTheDocument();
    renderMany.unmount();

    renderWithProviders(probe("media_library.add", undefined, { count: 0 }));
    expect(screen.getByText("Add")).toBeInTheDocument();
  });

  it("substitutes a plain argument from the catalogue, not from the defaultMessage", () => {
    renderWithProviders(probe("notifications.selectedCount", "IGNORED {count}", { count: 3 }));

    expect(screen.getByText("3 selected")).toBeInTheDocument();
  });
});

describe("a key the catalogue does not have", () => {
  /**
   * `@formatjs/intl` short-circuits to `defaultMessage` without reporting an
   * error while the requested locale IS the default locale. `renderWithProviders`
   * uses a throwing `onError`, so a render that completes proves no error fired.
   */
  it("renders its defaultMessage silently under the default locale", () => {
    renderWithProviders(probe("probe.absent.key", "Fallback copy"));

    expect(screen.getByText("Fallback copy")).toBeInTheDocument();
  });

  it("reports MISSING_TRANSLATION exactly once under another language and still renders English", () => {
    const codes: string[] = [];
    renderWithLocale(probe("probe.absent.key", "Fallback copy"), "de", {}, (code) => codes.push(code));

    expect(codes).toEqual(["MISSING_TRANSLATION"]);
    expect(screen.getByText("Fallback copy")).toBeInTheDocument();
  });
});

describe("a message rendered without its values", () => {
  /**
   * I7, react-intl's half: a message rendered without its values is an ERROR, not
   * a degraded render — react-intl reports FORMAT_ERROR and the value of `onError`
   * decides what happens next.
   *
   * What the app's own provider then does with that code is asserted in
   * `i18nProvider.test.ts` ("the provider's own error policy"), against the real
   * `components/IntlProvider.tsx`. It must NOT be inferred from here:
   * `renderWithProviders` installs the test harness's own throwing `onError`.
   */
  it("throws out of render instead of degrading", () => {
    expect(() => renderWithProviders(probe("notifications.selectedCount"))).toThrow(/FORMAT_ERROR/);
  });

  it("is not MISSING_TRANSLATION, so the app-level onError cannot swallow it", () => {
    const codes: string[] = [];
    renderWithLocale(probe("notifications.selectedCount"), "en", en, (code) => codes.push(code));

    expect(codes).toEqual(["FORMAT_ERROR"]);
  });
});

/**
 * Values that satisfy every placeholder in a message: `1` for anything numeric
 * or plural, an instant for date/time, a string that matches no `select` branch
 * (so a `select` without `other` fails here rather than in production).
 */
function valuesFor(message: string): Values {
  const values: Values = {};
  const walk = (elements: MessageFormatElement[]): void => {
    for (const el of elements) {
      if (el.type === TYPE.literal || el.type === TYPE.pound) continue;
      if (el.type === TYPE.tag) {
        // A rich-text tag (`<link>…</link>`) is formatted by a chunks function.
        values[el.value] = (chunks: unknown[]) => chunks.join("");
        walk(el.children);
        continue;
      }
      if (el.type === TYPE.number || el.type === TYPE.plural) values[el.value] = 1;
      else if (el.type === TYPE.date || el.type === TYPE.time) values[el.value] = new Date(0);
      else if (el.type === TYPE.select) values[el.value] = "__no_such_branch__";
      else values[el.value] = "x";
      if (el.type === TYPE.plural || el.type === TYPE.select) {
        for (const option of Object.values(el.options)) walk(option.value);
      }
    }
  };
  walk(parse(message));
  return values;
}

describe("every en message formats, not just parses", () => {
  // A skeleton the runtime rejects, or a `select` with no `other`,
  // parses cleanly and only blows up when a user hits that screen.
  it("formats with a full set of values", () => {
    const failures: string[] = [];
    for (const [key, message] of Object.entries(en)) {
      try {
        new IntlMessageFormat(message, "en").format(valuesFor(message));
      } catch (error) {
        failures.push(`${key}: ${(error as Error).message}`);
      }
    }

    expect(failures).toEqual([]);
  });
});

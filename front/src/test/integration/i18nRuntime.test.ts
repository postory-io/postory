/**
 * Every message of the real English catalogue through the real ICU formatter: what parses
 * (`locales/catalogue.test.ts`) can still throw inside render. What the app's provider does
 * with a missing or broken message: `i18nProvider.test.ts`.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { parse, TYPE, type MessageFormatElement } from "@formatjs/icu-messageformat-parser";
import IntlMessageFormat from "intl-messageformat";
import { describe, expect, it } from "vitest";

const LOCALES = resolve(dirname(fileURLToPath(import.meta.url)), "../../locales");
const en = JSON.parse(readFileSync(resolve(LOCALES, "en.json"), "utf8")) as Record<string, string>;

type Values = Record<string, string | number | Date | ((chunks: unknown[]) => string)>;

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

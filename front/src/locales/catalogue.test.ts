/**
 * The English message catalogue's own invariants — what must hold in `en.json`
 * before a single component renders. (That es.json and de.json carry the same keys
 * and placeholders is `node scripts/i18n.mjs check`'s.)
 *
 * `components/IntlProvider.tsx` swallows MISSING_TRANSLATION and **rethrows
 * everything else**, so a malformed ICU string or a translation that invented a
 * placeholder does not degrade: it throws inside render and takes the page to
 * the error boundary. Every case below is a real white-screen, not tidiness.
 *
 * One failure mode is invisible to `JSON.parse`, so this file reads the catalogue
 * as TEXT as well as data: a duplicated key (parse keeps the last one and reports
 * nothing).
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { parse } from "@formatjs/icu-messageformat-parser";
import { describe, expect, it } from "vitest";

import { resolvePostStatus } from "@/lib/postStatusStyle";
import type { ScheduledPostStatus } from "@/types/scheduled-post";

const HERE = dirname(fileURLToPath(import.meta.url));

type Catalogue = Record<string, string>;

const text = readFileSync(resolve(HERE, "en.json"), "utf8");
const en = { text, messages: JSON.parse(text) as Catalogue };

/** Keys as they appear in the raw file, duplicates included. */
function rawKeys(text: string): string[] {
  return [...text.matchAll(/^\s*"((?:[^"\\]|\\.)*)"\s*:/gm)].map((m) => JSON.parse(`"${m[1]}"`) as string);
}

describe("en.json", () => {
  const catalogue = en;
  it("parses as ICU in every entry, so no message can throw at render time", () => {
    const broken: string[] = [];
    for (const [key, value] of Object.entries(catalogue.messages)) {
      try {
        parse(value);
      } catch (error) {
        broken.push(`${key}: ${(error as Error).message}`);
      }
    }
    expect(broken).toEqual([]);
  });

  // JSON.parse keeps only the last of a duplicated key and says nothing.
  it("declares every key exactly once, which JSON.parse cannot tell us", () => {
    const keys = rawKeys(catalogue.text);
    const duplicated = keys.filter((key, i) => keys.indexOf(key) !== i);

    expect(duplicated).toEqual([]);
    expect(keys).toHaveLength(Object.keys(catalogue.messages).length);
  });

  // An empty translation renders as nothing at all; the id would at least
  // have been visible.
  it("has no empty or whitespace-only value", () => {
    const empty = Object.entries(catalogue.messages)
      .filter(([, value]) => typeof value !== "string" || value.trim() === "")
      .map(([key]) => key);

    expect(empty).toEqual([]);
  });

  it("is a catalogue of plain strings", () => {
    const nonString = Object.entries(catalogue.messages)
      .filter(([, value]) => typeof value !== "string")
      .map(([key]) => key);

    expect(nonString).toEqual([]);
  });
});

describe("post status labels", () => {
  const STATUSES: ScheduledPostStatus[] = [
    "pending",
    "publishing",
    "published",
    "failed",
    "cancelled",
    "skipped",
    "reminded",
  ];

  // PostStatusBadge/ScheduleIndicator format `st.labelKey` dynamically, so
  // a renamed key cannot be caught by the static call-site scan: it silently
  // falls back to `defaultLabel` forever.
  it("defines every labelKey resolvePostStatus can produce", () => {
    const styles = [
      ...STATUSES.map((status) => resolvePostStatus(status)),
      resolvePostStatus("pending", true),
      resolvePostStatus("pending", false, "reminder"),
    ];
    const keys = [...new Set(styles.map((style) => style.labelKey))];

    expect(keys.length).toBe(9);
    expect(keys.filter((key) => !(key in en.messages))).toEqual([]);
  });

  it("defines the composer-only draft status that has no ScheduledPost row", () => {
    expect(en.messages["post_status.draft"]).toBeTruthy();
  });
});

describe("key naming", () => {
  /**
   * The convention is `area.name_in_snake_case`. These seven predate it;
   * renaming a key is a source change in another file, so they are listed rather
   * than silently tolerated — the list must shrink, never grow.
   */
  const LEGACY_CAMEL_CASE = [
    "notifications.confirmDeleteAll",
    "notifications.deleteAll",
    "notifications.deleteSelected",
    "notifications.markAllRead",
    "notifications.seeAll",
    "notifications.selectAll",
    "notifications.selectedCount",
  ];

  it("follows area.name_in_snake_case apart from the known legacy keys", () => {
    const offenders = Object.keys(en.messages)
      .filter((key) => !/^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$/.test(key))
      .sort();

    expect(offenders).toEqual(LEGACY_CAMEL_CASE);
  });
});

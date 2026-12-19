import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { parseThemePalette } from "../../../../scripts/lib/themePalette.mjs";

import { createIntl } from "react-intl";

import { FAILED_FILL, STATUS_ICON, cardStatusKind, cardStatusTitle, cardStatusWord, type CardStatusKind } from "./cardStatus";

const FRONT = resolve(dirname(fileURLToPath(import.meta.url)), "../../../..");
const palette = parseThemePalette(readFileSync(resolve(FRONT, "src/app/globals.css"), "utf8"));

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}

/** `var(--name)` → the theme's hex. */
function hexOf(value: string, theme: Record<string, string>): string {
  const name = /^var\(--([\w-]+)\)$/.exec(value)?.[1];
  expect(name, `${value} is a palette token`).toBeTruthy();
  const hex = theme[name!];
  expect(hex, `--${name} is set`).toMatch(/^#[0-9a-f]{6}$/);
  return hex;
}

describe("a card's status", () => {
  const row = (status: string, mode: "auto" | "reminder" = "auto", platformDeleted = false) =>
    ({ status, mode, platformDeleted }) as Parameters<typeof cardStatusKind>[0];

  it("reads one kind per status, a draft and an overdue reminder first", () => {
    expect(cardStatusKind(row("pending"), true, false)).toBe("draft");
    expect(cardStatusKind(row("pending"), false, false)).toBe("scheduled");
    expect(cardStatusKind(row("pending", "reminder"), false, false)).toBe("reminder");
    expect(cardStatusKind(row("pending", "reminder"), false, true)).toBe("overdue");
    expect(cardStatusKind(row("reminded", "reminder"), false, false)).toBe("reminder");
    expect(cardStatusKind(row("publishing"), false, false)).toBe("publishing");
    expect(cardStatusKind(row("published"), false, false)).toBe("published");
    expect(cardStatusKind(row("published", "auto", true), false, false)).toBe("deleted");
    expect(cardStatusKind(row("failed"), false, false)).toBe("failed");
    expect(cardStatusKind(row("cancelled"), false, false)).toBe("cancelled");
    expect(cardStatusKind(row("skipped"), false, false)).toBe("skipped");
  });

  it("gives draft, scheduled, reminder, publishing, published and failed each their own colour", () => {
    const told: CardStatusKind[] = ["draft", "scheduled", "reminder", "publishing", "published", "failed"];
    for (const theme of [palette.light, palette.dark]) {
      const colours = told.map((k) => hexOf(STATUS_ICON[k].color, theme));
      expect(new Set(colours).size).toBe(told.length);
    }
  });

  for (const [themeName, theme] of Object.entries({ light: palette.light, dark: palette.dark })) {
    it(`draws every status icon at 3:1 or better on the card and the ground in ${themeName}`, () => {
      for (const [kind, { color }] of Object.entries(STATUS_ICON)) {
        for (const ground of ["card", "background"]) {
          const ratio = contrast(hexOf(color, theme), hexOf(`var(--${ground})`, theme));
          expect(ratio, `${kind} on ${ground} in ${themeName}: ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(3);
        }
      }
    });

    it(`reads the failure count at 4.5:1 in ${themeName}`, () => {
      const ratio = contrast(hexOf(FAILED_FILL.background, theme), hexOf(FAILED_FILL.color, theme));
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });
  }
});

describe("cardStatusWord", () => {
  const intl = createIntl({ locale: "en", messages: {}, onError: () => undefined });
  it("says a delivery whose gallery file was deleted needs new media, any other failure Failed", () => {
    expect(cardStatusWord("failed", intl, "media_unavailable")).toBe("Needs new media");
    expect(cardStatusWord("failed", intl, "rate_limited")).toBe("Failed");
    expect(cardStatusWord("scheduled", intl, "media_unavailable")).toBe("Scheduled");
  });
});

describe("cardStatusTitle", () => {
  const intl = createIntl({ locale: "en", messages: {}, onError: () => undefined });
  const row: Parameters<typeof cardStatusTitle>[1] = { failureCode: null, mediaReason: null, socialConnectionPlatform: "x", status: "pending", publishedPartCount: 0 };
  it("is the word, why a delivery failed, or where it was deleted", () => {
    expect(cardStatusTitle("scheduled", row, intl)).toBe("Scheduled");
    expect(cardStatusTitle("failed", { ...row, status: "failed", failureCode: "rate_limited" }, intl)).toMatch(/^Failed · .*posting limit/);
    expect(cardStatusTitle("deleted", { ...row, status: "published" }, intl)).toBe("Deleted from X");
  });
  it("says what an upload the network takes over several runs waits on, publishing only", () => {
    const yt = { ...row, socialConnectionPlatform: "youtube", status: "publishing" as const };
    expect(cardStatusTitle("publishing", { ...yt, deliveryStage: "uploading" }, intl)).toBe("Publishing · Uploading to YouTube…");
    expect(cardStatusTitle("publishing", { ...yt, deliveryStage: "processing" }, intl)).toBe("Publishing · YouTube is processing the video…");
    expect(cardStatusTitle("publishing", { ...yt, deliveryStage: "daily_limit" }, intl)).toBe("Publishing · Waiting for YouTube's daily upload limit");
    expect(cardStatusTitle("publishing", { ...row, status: "publishing" }, intl)).toBe("Publishing");
    expect(cardStatusTitle("scheduled", { ...yt, deliveryStage: "uploading" }, intl)).toBe("Scheduled");
  });
});

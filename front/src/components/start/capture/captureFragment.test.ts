import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";

import {
  CAPTURE_LIMITS,
  decodeCapture,
  readCaptureParam,
  stripCaptureParam,
} from "./captureFragment";

/** What the extension writes: base64url of the UTF-8 JSON, no padding. */
function encode(payload: unknown): string {
  const bytes = new TextEncoder().encode(JSON.stringify(payload));
  let binary = "";
  bytes.forEach((b) => (binary += String.fromCharCode(b)));
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

const page = { v: 1, kind: "page", url: "https://example.com/a?b=1", title: "An article" };
const selection = { v: 1, kind: "selection", url: "https://example.com/a", title: "An article", text: "A line." };

describe("decodeCapture", () => {
  it("reads a page", () => {
    expect(decodeCapture(encode(page))).toEqual({
      ok: true,
      capture: { kind: "page", url: "https://example.com/a?b=1", host: "example.com", title: "An article", text: "" },
    });
  });

  it("reads a Ukrainian selection intact", () => {
    const text = "Привіт, світе! Ґанок і їжак — «лапки» 👋\nДругий рядок.";
    const read = decodeCapture(encode({ ...selection, text, title: "Стаття" }));
    expect(read).toMatchObject({ ok: true, capture: { kind: "selection", text, title: "Стаття" } });
  });

  it("takes a padded value too", () => {
    const raw = encode(page);
    expect(decodeCapture(raw + "=".repeat((4 - (raw.length % 4)) % 4)).ok).toBe(true);
  });

  it.each([
    ["javascript: URL", { ...page, url: "javascript:alert(1)" }],
    ["data: URL", { ...page, url: "data:text/html,hi" }],
    ["file: URL", { ...page, url: "file:///etc/passwd" }],
    ["relative URL", { ...page, url: "/app" }],
    ["no URL", { v: 1, kind: "page", title: "x" }],
    ["URL over the limit", { ...page, url: `https://example.com/${"a".repeat(CAPTURE_LIMITS.url)}` }],
    ["title not a string", { ...page, title: 5 }],
    ["another version", { ...page, v: 2 }],
    ["another kind", { ...page, kind: "image" }],
    ["empty selection", { ...selection, text: "   \n " }],
    ["selection without text", { v: 1, kind: "selection", url: "https://example.com" }],
    ["selection text not a string", { ...selection, text: ["a"] }],
    ["an array", [page]],
  ])("refuses %s as unreadable", (_name, payload) => {
    expect(decodeCapture(encode(payload))).toEqual({ ok: false, reason: "unreadable" });
  });

  it.each([
    ["empty", ""],
    ["not base64url", "!!!"],
    ["not JSON", btoa("{nope")],
    ["not UTF-8", btoa("\xff\xfe\xfd")],
  ])("refuses a value that is %s", (_name, raw) => {
    expect(decodeCapture(raw)).toEqual({ ok: false, reason: "unreadable" });
  });

  it("cuts a title over the limit by code points, as the extension does (an emoji title read)", () => {
    // 342 UTF-16 units, 300 code points: what the extension sent for "…".
    const title = "Новини дня " + "🚀🔥".repeat(21) + "x".repeat(247);
    expect([...title].length).toBe(300);
    expect(decodeCapture(encode({ ...page, title }))).toMatchObject({ ok: true, capture: { title } });
    const long = "t".repeat(CAPTURE_LIMITS.title + 5);
    expect(decodeCapture(encode({ ...page, title: long }))).toMatchObject({
      ok: true,
      capture: { title: "t".repeat(CAPTURE_LIMITS.title) },
    });
    // Never a broken surrogate pair at the cut.
    const emoji = decodeCapture(encode({ ...page, title: "🚀".repeat(CAPTURE_LIMITS.title + 1) }));
    expect(emoji).toMatchObject({ ok: true, capture: { title: "🚀".repeat(CAPTURE_LIMITS.title) } });
  });

  it("takes a selection at the limit and refuses one over it, never cut short", () => {
    const at = "я".repeat(CAPTURE_LIMITS.text);
    expect(decodeCapture(encode({ ...selection, text: at }))).toMatchObject({ ok: true, capture: { text: at } });
    expect(decodeCapture(encode({ ...selection, text: at + "я" }))).toEqual({ ok: false, reason: "text_too_long" });
  });

  it("refuses an oversized raw value as too long without decoding it", () => {
    expect(decodeCapture("A".repeat(300_000))).toEqual({ ok: false, reason: "text_too_long" });
  });

  it("keeps the text plain: line breaks normalised, control characters dropped", () => {
    const read = decodeCapture(encode({ ...selection, text: "a\r\nb\u0000c\td" }));
    expect(read).toMatchObject({ ok: true, capture: { text: "a\nbc\td" } });
  });
});

describe("the fragment", () => {
  it("reads the capture param among others", () => {
    expect(readCaptureParam("#x=1&postory-capture=abc_-")).toBe("abc_-");
    expect(readCaptureParam("#x=1")).toBeNull();
    expect(readCaptureParam("")).toBeNull();
  });

  it("strips only the capture param", () => {
    expect(stripCaptureParam("#postory-capture=abc")).toBe("");
    expect(stripCaptureParam("#x=1&postory-capture=abc&y=2")).toBe("#x=1&y=2");
  });
});

describe("its copy", () => {
  it.each([
    "start.capture.unreadable",
    "start.capture.too_long",
    "start.capture.instruction_page",
    "start.capture.instruction_selection",
  ])("%s is in en.json", (id) => {
    expect((en as Record<string, string>)[id]).toBeTruthy();
  });
});

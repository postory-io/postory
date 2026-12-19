/** The tool review shows where two versions differ. */
import { describe, expect, it } from "vitest";

import { descriptionChange, jsonLineChange } from "./textChange";

describe("descriptionChange", () => {
  it("marks only the changed words and cuts long common text to a little context", () => {
    const common = Array.from({ length: 40 }, (_, i) => `w${i}`).join(" ");
    const { before, after } = descriptionChange(`${common} end`, `${common} now also updates end`);
    expect(before.filter((p) => p.changed)).toEqual([]);
    expect(after.filter((p) => p.changed).map((p) => p.text)).toEqual(["now also updates "]);
    expect(after[0].text.startsWith("…")).toBe(true);
    expect(after[0].text).not.toContain("w0 ");
  });
});

describe("jsonLineChange", () => {
  it("marks added lines and keeps the matching context on both sides, the rest as one gap", () => {
    const head = Array.from({ length: 10 }, (_, i) => `  "k${i}": ${i},`);
    const old = ["{", ...head, '  "q": "string"', "}"].join("\n");
    const now = ["{", ...head, '  "q": "string",', '  "update": "object"', "}"].join("\n");
    const { before, after } = jsonLineChange(old, now);
    expect(after.filter((p) => p.changed).map((p) => p.text)).toEqual(['  "q": "string",', '  "update": "object"']);
    expect(before.filter((p) => p.changed).map((p) => p.text)).toEqual(['  "q": "string"']);
    expect(before[0]).toEqual({ text: "…", changed: false, gap: true });
    expect(after[0]).toEqual({ text: "…", changed: false, gap: true });
    expect(after.map((p) => p.text)).toContain('  "k9": 9,');
  });

  it("shows the whole text when nothing differs line by line", () => {
    expect(jsonLineChange("{}", "{}").after).toEqual([{ text: "{}", changed: false }]);
  });
});

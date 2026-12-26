/**
 * Grok Bot hands a card only the first ~20,000 characters of a tool's text and no `_meta` (live 2026-12-24), so a long
 * list of drafts ended inside an item and the card showed an error. The bridge draws the items that came whole.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";

const bridge = readFileSync(join(__dirname, "../../../../../back/app/mcp/widgets/templates/_bridge.js"), "utf8");
const wholeItems = new Function(`${/\n {2}function wholeItems\([\s\S]*?\n {2}\}\n/.exec(bridge)![0]}return wholeItems;`)() as (
  text: string,
) => Record<string, unknown> | null;

const items = [0, 1, 2].map((n) => ({ id: n, text: `Say "hi" ]} \\ ${n}`, parts: [{ text: "one" }, { text: "two" }] }));
const text = JSON.stringify({ acting: { all: [1] }, networks: [{ id: "x" }], items, has_more: true });
const at = (part: string) => text.indexOf(part);

test("every cut inside the list keeps exactly the items that came whole", () => {
  const second = at('{"id":1');
  const third = at('{"id":2');
  for (let end = second; end < at(',"has_more"') - 1; end++) {
    const got = wholeItems(`${text.slice(0, end)}`);
    expect(got).toEqual({ acting: { all: [1] }, networks: [{ id: "x" }], items: items.slice(0, end < third - 1 ? 1 : 2) });
  }
});

test("a cut before the first whole item is no list, never an empty one", () => {
  expect(wholeItems(text.slice(0, at('{"id":1') - 5))).toBeNull();
  expect(wholeItems(text.slice(0, at('"items"') + 8))).toBeNull();
  expect(wholeItems("Something went wrong")).toBeNull();
});

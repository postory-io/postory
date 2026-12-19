/**
 * A card in ChatGPT gets a refused call as a failed request whose words hold Postory's answer printed as a Python
 * string, so it showed "Try again" for every refusal (live 12-12). The bridge takes our JSON out of it whole.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";

const bridge = readFileSync(join(__dirname, "../../../../../back/app/mcp/widgets/templates/_bridge.js"), "utf8");
const cut = (name: string) => new RegExp(`\\n  function ${name}\\([\\s\\S]*?\\n  \\}\\n`).exec(bridge)![0];
const refusalIn = new Function(`${cut("refusalIn")}${cut("firstObject")}${/ {2}function isObj.*\n/.exec(bridge)![0]}return refusalIn;`)() as (
  e: unknown,
) => Record<string, unknown> | null;

const body = {
  code: "account_choice_required",
  message: 'It wasn\'t made: "pick {one}"',
  accounts: [{ connection_id: "a", label: "Kiln's · X" }],
};
// What Python's repr() makes of the JSON a server sends with every letter escaped to ASCII.
const ascii = JSON.stringify(body).replace("·", "\\u00b7");
const printed = `'${ascii.replace(/\\/g, "\\\\").replace(/'/g, "\\'")}'`;

test("the refusal inside ChatGPT's error is read whole", () => {
  const detail = `Error code: INVALID_ARGUMENT; Error calling MCP tool: [TextContent(type='text', text=${printed}, annotations=None)]`;
  expect(refusalIn(new Error(JSON.stringify({ detail })))).toEqual(body);
  expect(refusalIn(new Error(detail))).toEqual(body);
});

test("a refusal in plain JSON is read too, and an error without one is none", () => {
  expect(refusalIn(new Error(`refused: ${JSON.stringify(body)} (400)`))).toEqual(body);
  for (const none of [new Error("timeout"), new Error('{"code":'), new Error('{"detail":"no"}'), undefined]) {
    expect(refusalIn(none)).toBeNull();
  }
});

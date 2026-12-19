/**
 * `/docs/api` reads its routes from the contract copy — every public
 * operation, with its scope and limit class — never from a hand-kept list.
 */
import { IntlMessageFormat } from "intl-messageformat";
import { describe, expect, it } from "vitest";

import { SALE_ONLY_ERRORS } from "@/content/api/editionDocs";
import openapi from "@/content/api/openapi.v1.json";
import { SELLS } from "@/edition/sells";

import { REFERENCE, apiOperations, byTag, cleanText, errorsByStatus, prettyJson, typeOf } from "./apiDocs";
import { BODY_EXAMPLES, RESPONSE_EXAMPLES } from "./apiExamples";
import { ERROR_HELP } from "./apiErrors";

const contractRoutes = Object.entries(openapi.paths as Record<string, Record<string, Record<string, unknown>>>).flatMap(
  ([path, item]) =>
    Object.entries(item)
      .filter(([, op]) => "x-postory-operation" in op)
      .map(([method]) => `${method.toUpperCase()} ${path}`)
);

/** The JSON a curl example sends: the `-d '…'` argument, shell quoting undone. */
function bodyOf(curl: string): unknown {
  const match = curl.match(/-d '([\s\S]*)'$/);
  if (!match) throw new Error("no body");
  return JSON.parse(match[1].replace(/'\\''/g, "'"));
}

describe("apiOperations", () => {
  const ops = apiOperations();

  it("renders exactly the contract's public routes", () => {
    expect(ops.map((op) => `${op.method} ${op.path}`).sort()).toEqual([...contractRoutes].sort());
    expect(new Set(ops.map((op) => op.id)).size).toBe(ops.length);
  });

  it("gives every operation its scope and limit class from the reference", () => {
    for (const op of ops) {
      expect(REFERENCE.operations[op.operation], op.operation).toBeDefined();
      expect(op.scope).toMatch(/^postory:/);
    }
  });

  it("lists POST /api/v1/posts with its header, its mode and its body fields", () => {
    const post = ops.find((op) => op.method === "POST" && op.path === "/api/v1/posts");
    expect(post?.success).toBe("201");
    expect(post?.params.find((p) => p.name === "Idempotency-Key")).toMatchObject({ where: "header", required: false });
    expect(post?.params[0].description).toMatch(/replayed for 24 hours/);
    const mode = post?.body.find((field) => field.name === "mode");
    expect(mode).toMatchObject({ type: '"draft" | "schedule" | "queue" | "now"', facts: { default: '"draft"' } });
    // Not required: a `set` (or media) may give the post instead.
    expect(post?.body.find((field) => field.name === "parts")).toMatchObject({ required: false, type: "ThreadPart[]", facts: { minItems: 1, maxItems: 25 } });
    // An array of objects is expanded one level: each part's own fields.
    expect(post?.body.find((field) => field.name === "parts[].text")).toMatchObject({ depth: 1, type: "string" });
  });


  it("builds every other body from the schema's required fields, as valid JSON", () => {
    for (const op of ops) {
      if (!op.requestExample.includes(" -d ")) continue;
      expect(() => bodyOf(op.requestExample), op.id).not.toThrow();
    }
    const reschedule = ops.find((op) => op.path === "/api/v1/deliveries/{scheduled_post_id}/reschedule")!;
    const body = bodyOf(reschedule.requestExample) as Record<string, unknown>;
    expect(Object.keys(body).length).toBeGreaterThan(0);
  });

  it("shapes each success answer as valid JSON, and lists the other statuses with their descriptions", () => {
    for (const op of ops) expect(() => JSON.parse(op.responseExample ?? "null"), op.id).not.toThrow();
    const me = ops.find((op) => op.path === "/api/v1/me")!;
    expect(JSON.parse(me.responseExample!)).toMatchObject({ user_id: "<user_id>", key: { kind: "api_key" } });
    const create = ops.find((op) => op.method === "POST" && op.path === "/api/v1/posts")!;
    const sold = SELLS ? ["402"] : []; // an edition that sells nothing never runs out of credits
    expect(create.statuses.map((s) => s.status)).toEqual(["202", "400", "401", ...sold, "403", "404", "409", "422", "429"]);
    expect(create.statuses.find((s) => s.status === "429")?.description).toMatch(/Retry-After/);
  });

  it("groups by tag and lists every error code under its status", () => {
    expect(byTag(ops).flatMap(([, group]) => group)).toHaveLength(ops.length);
    const errors = new Map(errorsByStatus());
    expect(errors.get(403)).toContain("scope_required");
    expect(errors.get(429)).toContain("rate_limited");
  });

  it("sends Content-Type with every curl body (without it the API answers 422)", () => {
    const withBody = ops.filter((op) => op.requestExample.includes(" -d "));
    expect(withBody.length).toBeGreaterThan(5);
    for (const op of withBody) expect(op.requestExample, op.id).toContain('-H "Content-Type: application/json"');
  });

  it("never shows an empty object or array for a field the contract does not describe", () => {
    for (const op of ops) {
      for (const text of [op.responseExample ?? "", op.requestExample]) {
        expect(text, op.id).not.toMatch(/\{\s*\}|\[\s*\{\s*\}\s*\]|\[\s*null\s*\]/);
      }
    }
  });

  it("answers the most-read operations with their hand-written example", () => {
    for (const key of Object.keys(RESPONSE_EXAMPLES)) {
      const [method, path] = key.split(" ");
      const op = ops.find((row) => row.method === method && row.path === path);
      expect(op, key).toBeDefined();
      expect(JSON.parse(op!.responseExample!)).toEqual(RESPONSE_EXAMPLES[key]);
    }
    const cancel = ops.find((op) => op.path === "/api/v1/deliveries/{scheduled_post_id}/cancel")!;
    expect(cancel.requestExample).toContain('"return_to_draft": true');
  });

  it("shows an answer for every operation, the contract's or a hand-written one", () => {
    // Every success answers a JSON body (no 204 in the contract): one the
    // contract cannot shape (free-form objects) gets a RESPONSE_EXAMPLES entry.
    const bare = ops.filter((op) => !op.responseExample).map((op) => `${op.method} ${op.path}`);
    expect(bare).toEqual([]);
  });

  it("explains every code the errors page lists", () => {
    const missing = REFERENCE.errors.map((error) => error.code).filter((code) => !SALE_ONLY_ERRORS.has(code) && !(code in ERROR_HELP));
    expect(missing).toEqual([]);
  });

  it("formats every code's help with no values (a `{post_id}` is an ICU placeholder: the errors page throws)", () => {
    const broken = Object.entries(ERROR_HELP).filter(([, message]) => {
      try {
        new IntlMessageFormat(message.defaultMessage as string, "en").format();
        return false;
      } catch {
        return true;
      }
    });
    expect(broken.map(([code]) => code)).toEqual([]);
  });
});

describe("typeOf", () => {
  it("drops null from a union and names arrays and refs", () => {
    expect(typeOf({ anyOf: [{ type: "string" }, { type: "null" }] })).toBe("string");
    expect(typeOf({ type: "array", items: { $ref: "#/components/schemas/NewPart" } })).toBe("NewPart[]");
    expect(typeOf(undefined)).toBe("any");
  });
});

describe("cleanText", () => {
  it("reads docstring ``names`` as `names` and joins wrapped lines into paragraphs", () => {
    expect(cleanText("A ``create_draft``'s\nfields.\n\nSecond.")).toBe("A `create_draft`'s fields.\n\nSecond.");
  });
});

describe("prettyJson", () => {
  it("keeps what fits on one line and opens the rest one level at a time", () => {
    const value = { parts: [{ text: "Hello from the Postory API" }], mode: "draft", connection_ids: ["<connection_id from accounts>"] };
    expect(prettyJson(value)).toBe(
      '{\n  "parts": [{"text": "Hello from the Postory API"}],\n  "mode": "draft",\n  "connection_ids": ["<connection_id from accounts>"]\n}'
    );
    expect(JSON.parse(prettyJson(value))).toEqual(value);
    expect(prettyJson({ a: 1 })).toBe('{"a": 1}');
  });
});

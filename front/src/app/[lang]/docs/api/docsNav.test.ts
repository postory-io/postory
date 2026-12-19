/**
 * The docs site's map comes from the contract: one reference page per tag, the
 * sidebar order prev/next follow, and every fragment of the old one-page
 * `/docs/api` sent to its new page.
 */
import { describe, expect, it } from "vitest";

import openapi from "@/content/api/openapi.v1.json";

import { apiOperations } from "./apiDocs";
import { TAG_SUMMARIES, tagDescription } from "./docsMetadata";
import { docsIndexedPaths, docsNav, legacyHashTargets, referenceTags } from "./docsNav";

const contractTags = [
  ...new Set(
    Object.values(openapi.paths as Record<string, Record<string, { tags?: string[]; "x-postory-operation"?: string }>>)
      .flatMap((item) => Object.values(item))
      .filter((op) => op["x-postory-operation"])
      .map((op) => op.tags?.[0] ?? "Other")
  ),
].sort();

describe("docsNav", () => {
  it("gives every contract tag its own reference page, none hand-listed", () => {
    expect(referenceTags().map((t) => t.tag).sort()).toEqual(contractTags);
    expect(referenceTags().find((t) => t.tag === "Accounts")).toMatchObject({ slug: "accounts" });
  });

  it("orders the sidebar: getting started, guides, then the reference index and its groups", () => {
    const [start, guides, reference] = docsNav();
    expect(start.items.map((i) => i.href)).toEqual([
      "/docs/api",
      "/docs/api/quickstart",
      "/docs/api/authentication",
      "/docs/api/idempotency",
      "/docs/api/post-modes",
    ]);
    expect(guides.items.map((i) => i.href)).toEqual(["/docs/api/errors", "/docs/api/rate-limits", "/docs/api/webhooks"]);
    expect(reference.items[0].href).toBe("/docs/api/reference");
    expect(reference.items).toHaveLength(contractTags.length + 1);
  });

  it("indexes every page but the errors page", () => {
    const paths = docsIndexedPaths();
    expect(paths).not.toContain("/docs/api/errors");
    expect(paths).toContain("/docs/api/reference/posts");
  });

  it("sends each old fragment to its new page and anchor", () => {
    const targets = legacyHashTargets(apiOperations(), ["post.published"]);
    expect(targets.modes).toBe("/docs/api/post-modes");
    expect(targets.errors).toBe("/docs/api/errors");
    expect(targets["ref-drafts"]).toBe("/docs/api/reference/drafts");
    expect(targets["post-api-v1-posts"]).toBe("/docs/api/reference/posts#post-api-v1-posts");
    expect(targets["event-post-published"]).toBe("/docs/api/webhooks#event-post-published");
  });
});

describe("reference tag descriptions", () => {
  it("gives every contract tag its own description of at most 160 characters", () => {
    const tags = referenceTags();
    const descriptions = tags.map(({ tag, count }) => tagDescription(tag, count));
    for (const { tag } of tags) expect(TAG_SUMMARIES[tag], tag).toBeDefined();
    for (const text of descriptions) expect(text.length, text).toBeLessThanOrEqual(160);
    expect(new Set(descriptions).size).toBe(descriptions.length);
  });
});

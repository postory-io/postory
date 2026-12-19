/**
 *
 * The post pipeline has no runtime validation anywhere: a renamed backend field
 * becomes `undefined` in the domain object and the UI silently flips a setting
 * or drops a thread part. These tests drive the REAL `apiRequest` against a
 * schema-faithful `PostResponse` and assert on the request the FE puts back on
 * the wire, which is the only place that corruption is visible.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { getPost, updatePost } from "@/services/posts";
import { fetchDraftPosts } from "@/services/calendarTimeline";
import type { PartInput } from "@/types/post";

import { backendPost, backendPostMedia, type WirePost } from "@/test/factories/backend";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { AT_DATE, backendIso } from "@/test/support/time";

// These are multi-request integration cases and the whole FE suite runs its
// files in parallel; the 5 s default trips on a loaded machine long before any
// of them is genuinely slow. Raised per FILE (not in vitest.config.mts, which is
// shared) so a real hang still fails rather than hanging the run.
vi.setConfig({ testTimeout: 30_000 });

/**
 * The richest shape `GET /api/posts/{id}` produces: a thread whose part 1 and
 * part 2 both carry media, a per-account override map, and a calendar link. Every
 * one of those is a field the composer must hand straight back on save.
 */
function threadWirePost(): WirePost {
  return backendPost({
    id: "post-round-trip",
    content: "part one",
    thread: true,
    status: "draft",
    segments: [
      { id: "seg-2", content: "part two", media: [backendPostMedia({ id: "m-2", position: 0 })] },
      { id: "seg-3", content: "part three", media: [] },
    ],
    media: [backendPostMedia({ id: "m-1", position: 0 })],
    social_connection_id: "conn-x",
    social_connection_platform: "x",
    social_connection_username: "tester",
    topic_tag: "build-in-public",
    community_id: "1234567890",
    // false, not absent — the `?? true` default must not overwrite it.
    share_with_followers: false,
    is_ghost: true,
    per_connection_settings: {
      "conn-threads": {
        content_override: "threads copy",
        topic_tag: null,
        community_id: null,
        share_with_followers: false,
        is_ghost: false,
      },
    },
    event_date: backendIso(AT_DATE),
  });
}

/** What the composer sends back: the whole post, unedited except the copy. */
function partsFromPost(post: Awaited<ReturnType<typeof getPost>>): PartInput[] {
  return [
    { content: post.content, mediaIds: post.media.map((m) => m.id) },
    ...post.segments.map((s) => ({ id: s.id, content: s.content, mediaIds: s.media.map((m) => m.id) })),
  ];
}

describe("A full post round-trip", () => {
  it("hands every field the GET produced straight back on save, with nothing dropped or nulled", async () => {
    const wire = threadWirePost();
    server.use(
      http.get(api("/api/posts/:id"), () => HttpResponse.json(wire)),
      http.put(api("/api/posts/:id"), () => HttpResponse.json(wire)),
    );
    const requests = captureRequests();

    const post = await getPost("post-round-trip");

    // The parse half: the two defaults that silently flip a user's settings.
    expect(post.shareWithFollowers).toBe(false);
    expect(post.isGhost).toBe(true);
    expect(post.isThread).toBe(true);
    expect(post.segments.map((s) => s.content)).toEqual(["part two", "part three"]);
    expect(post.segments[0].media.map((m) => m.id)).toEqual(["m-2"]);
    expect(post.perConnectionSettings?.["conn-threads"]).toEqual({
      contentOverride: "threads copy",
      topicTag: null,
      communityId: null,
      shareWithFollowers: false,
      isGhost: false,
    });

    await updatePost(post.id, {
      content: "part one, edited",
      parts: partsFromPost(post),
      topicTag: post.topicTag,
      communityId: post.communityId,
      socialConnectionId: post.socialConnectionId,
      shareWithFollowers: post.shareWithFollowers,
      isGhost: post.isGhost,
      eventDate: post.eventDate,
      connectionContentOverrides: { "conn-threads": "threads copy" },
    });

    const seen = await requests.matching("/api/posts/post-round-trip");
    expect(seen.map((r) => r.method)).toEqual(["GET", "PUT"]);
    const put = seen[1];
    const body = put.jsonBody as Record<string, unknown>;
    expect(body).toEqual({
      content: "part one, edited",
      parts: [
        { content: "part one", media_ids: ["m-1"] },
        { id: "seg-2", content: "part two", media_ids: ["m-2"] },
        { id: "seg-3", content: "part three", media_ids: [] },
      ],
      topic_tag: "build-in-public",
      community_id: "1234567890",
      social_connection_id: "conn-x",
      share_with_followers: false,
      is_ghost: true,
      event_date: wire.event_date,
      connection_content_overrides: { "conn-threads": "threads copy" },
    });
    // `undefined` in a PUT body means "field silently dropped by JSON.stringify".
    expect(Object.values(body).some((v) => v === undefined)).toBe(false);
  });
});

describe("Cursor pagination across page seams", () => {
  it("returns every row exactly once and forwards the server's cursor verbatim", async () => {
    // Built once: 250 factory calls inside the handler makes the case slow
    // enough to trip the 5 s timeout on a loaded machine, for no extra coverage.
    const page = (offset: number, rows: number, next: string | null) => ({
      posts: Array.from({ length: rows }, (_, i) =>
        backendPost({ id: `p-${offset + i}`, status: "draft" }),
      ),
      next_cursor: next,
      has_more: next !== null,
    });
    const pages = [
      page(0, 100, "cursor::eyJhIjoxfQ=="),
      page(100, 100, "cursor::eyJhIjoyfQ=="),
      page(200, 50, null),
    ];
    let call = 0;
    server.use(
      http.get(api("/api/posts"), () => HttpResponse.json(pages[Math.min(call++, 2)])),
    );
    const requests = captureRequests();

    const items = await fetchDraftPosts(undefined, "2026-07-01T00:00:00", "2026-07-31T23:59:59", true);

    expect(items).toHaveLength(250);
    expect(new Set(items.map((i) => i.postId)).size).toBe(250);
    const seen = await requests.matching("/api/posts");
    expect(seen.map((r) => r.searchParams.cursor)).toEqual([
      undefined,
      "cursor::eyJhIjoxfQ==",
      "cursor::eyJhIjoyfQ==",
    ]);
    // `limit` must stay inside the endpoint's `le=100`, or every call 422s.
    expect(new Set(seen.map((r) => r.searchParams.limit))).toEqual(new Set(["100"]));
  });
});

describe("Runaway pagination guard", () => {
  it("stops after 10 pages when the server never says it is done", async () => {
    server.use(
      http.get(api("/api/posts"), () =>
        HttpResponse.json({
          posts: [backendPost({ status: "draft" })],
          next_cursor: "always-more",
          has_more: true,
        }),
      ),
    );
    const requests = captureRequests();

    const items = await fetchDraftPosts(undefined, "2026-07-01T00:00:00", "2026-07-31T23:59:59", true);

    expect(await requests.count("/api/posts")).toBe(10);
    expect(items).toHaveLength(10);
  });
});

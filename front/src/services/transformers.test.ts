/**
 * `posts.transformPost` + the request bodies `posts.ts` builds.
 *
 * The transformers are the second silent-corruption surface in this layer:
 * ~40 hand-written `snake_case -> camelCase` mappings with `??` defaults and no
 * runtime validation, so a renamed backend field yields `undefined` rather than
 * an error. Every `?? true` / `?? false` default gets its own case because the
 * failure mode is a user's privacy or ghost-posting setting silently flipping.
 *
 * The wire fixtures (`backendPost`) and the expected domain objects are written
 * independently on purpose — deriving one from the other would make the test a
 * tautology.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import {
  createPost,
  deleteAllPostsByStatus,
  listPosts,
  transformPost,
  updatePost,
  type BackendPost,
} from "./posts";

import { backendPost, backendPostMedia } from "@/test/factories/backend";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

const POST_ID = "11111111-1111-4111-8111-111111111111";

/** `backendPost` types its overrides loosely; the service's own type is stricter. */
const wire = (o: Parameters<typeof backendPost>[0] = {}) => backendPost(o) as unknown as BackendPost;

describe("transformPost", () => {
  it("maps every wire field onto its camelCase counterpart", () => {
    const media = backendPostMedia({ id: "m1", position: 0 });
    const result = transformPost(
      wire({
        id: POST_ID,
        content: "hello",
        status: "draft",
        model: "gpt",
        social_connection_id: "c1",
        social_connection_platform: "x",
        social_connection_username: "tester",
        social_connection_avatar_url: "https://a/avatar.png",
        topic_tag: "growth",
        community_id: "com1",
        share_with_followers: true,
        is_ghost: false,
        media: [media],
        created_at: "2026-07-15T10:30:00Z",
        updated_at: "2026-07-15T11:00:00Z",
        event_date: "2026-07-16T09:00:00Z",
      }),
    );

    expect(result).toEqual({
      id: POST_ID,
      content: "hello",
      segments: [],
      isThread: false,
      status: "draft",
      model: "gpt",
      socialConnectionId: "c1",
      socialConnectionPlatform: "x",
      socialConnectionUsername: "tester",
      socialConnectionAvatarUrl: "https://a/avatar.png",
      // (a Telegram chat with no @username goes by its title): null when the wire omits it.
      socialConnectionDisplayName: null,
      topicTag: "growth",
      communityId: "com1",
      shareWithFollowers: true,
      isGhost: false,
      perConnectionSettings: {},
      media: [
        {
          id: "m1",
          publicUrl: media.public_url,
          mediaType: "image",
          mimeType: "image/jpeg",
          fileSize: 120_000,
          fileName: "photo.jpg",
          status: "uploaded",
          position: 0,
          uploadedAt: media.uploaded_at,
          expiresAt: null,
        },
      ],
      createdAt: "2026-07-15T10:30:00Z",
      updatedAt: "2026-07-15T11:00:00Z",
      eventDate: "2026-07-16T09:00:00Z",
      // Absent on the wire ⇒ [] , so a caller can .map() it without a guard.
      deliveredConnectionIds: [],
      // (MCP attribution) added both; null when the wire omits them.
      createdVia: null,
      mcpClientKind: null,
      mcpClientLabel: null,
      // The post's own first comment: null when the wire omits it.
      firstComment: null,
      firstCommentDelaySeconds: null,
    });
  });

  it("turns absent collections into empty arrays so every call site can .map() safely", () => {
    const raw = wire();
    delete (raw as Partial<BackendPost>).segments;
    delete (raw as Partial<BackendPost>).media;

    const result = transformPost(raw);

    expect(result.segments).toEqual([]);
    expect(result.media).toEqual([]);
  });

  it("keeps an explicit share_with_followers:false — the ?? default must not clobber a real choice", () => {
    // A flipped false here silently broadcasts a Threads post the user asked to
    // keep off their followers' feeds.
    expect(transformPost(wire({ share_with_followers: false })).shareWithFollowers).toBe(false);
  });

  it("defaults share_with_followers to true when the backend omits it", () => {
    const raw = wire();
    delete (raw as Partial<BackendPost>).share_with_followers;

    expect(transformPost(raw).shareWithFollowers).toBe(true);
  });

  it.each([
    [undefined, false],
    [false, false],
    [true, true],
  ])("maps is_ghost %s to %s", (input, expected) => {
    const raw = wire();
    if (input === undefined) delete (raw as Partial<BackendPost>).is_ghost;
    else raw.is_ghost = input;

    expect(transformPost(raw).isGhost).toBe(expected);
  });

  it("applies per-connection defaults when the backend sends a null entry", () => {
    const result = transformPost(
      wire({ per_connection_settings: { c1: null as unknown as Record<string, unknown> } }),
    );

    expect(result.perConnectionSettings?.c1).toEqual({
      contentOverride: null,
      topicTag: null,
      communityId: null,
      shareWithFollowers: true,
      isGhost: false,
    });
  });

  it("maps a draft's target marker, and keeps an entry's unmapped keys as its network settings", () => {
    const result = transformPost(
      wire({
        per_connection_settings: {
          marked: { target: true },
          plain: { content_override: "v", some_future_key: 1 } as Record<string, unknown>,
        },
      }),
    );

    expect(result.perConnectionSettings?.marked).toEqual({
      contentOverride: null,
      topicTag: null,
      communityId: null,
      shareWithFollowers: true,
      isGhost: false,
      target: true,
    });
    // A key the transformer does not map is a network setting, kept as sent.
    expect(result.perConnectionSettings?.plain).toEqual({
      contentOverride: "v",
      topicTag: null,
      communityId: null,
      shareWithFollowers: true,
      isGhost: false,
      networkSettings: { some_future_key: 1 },
    });
  });


  it("preserves per-part media order — a reordered thread attaches the wrong image", () => {
    const result = transformPost(
      wire({
        segments: [
          {
            id: "seg-2",
            content: "part 2",
            media: [
              backendPostMedia({ id: "b", position: 1 }),
              backendPostMedia({ id: "a", position: 0 }),
            ],
          },
        ],
      }),
    );

    expect(result.segments[0].media.map((m) => m.id)).toEqual(["b", "a"]);
    expect(result.segments[0].media.map((m) => m.position)).toEqual([1, 0]);
  });
});

describe("post request bodies", () => {
  function serveEcho() {
    const requests = captureRequests();
    server.use(
      http.put(api(`/api/posts/${POST_ID}`), () => HttpResponse.json(backendPost({ id: POST_ID }))),
      http.post(api("/api/posts"), () => HttpResponse.json(backendPost(), { status: 201 })),
    );
    return requests;
  }

  it("omits an absent part id rather than sending `id: undefined`, and renames mediaIds", async () => {
    const requests = serveEcho();

    await updatePost(POST_ID, {
      parts: [
        { content: "one", mediaIds: ["m1"] },
        { id: "seg-2", content: "two", mediaIds: [] },
      ],
    });

    const [req] = await requests.matching(`/api/posts/${POST_ID}`);
    expect(req.jsonBody).toEqual({
      parts: [
        { content: "one", media_ids: ["m1"] },
        { id: "seg-2", content: "two", media_ids: [] },
      ],
    });
  });

  it("sends an empty content string — clearing a post is a real edit, not a no-op", async () => {
    const requests = serveEcho();

    await updatePost(POST_ID, { content: "" });

    const [req] = await requests.matching(`/api/posts/${POST_ID}`);
    expect(req.jsonBody).toEqual({ content: "" });
  });

  it("sends nothing at all for an empty patch — no stray keys the backend would apply", async () => {
    const requests = serveEcho();

    await updatePost(POST_ID, {});

    const [req] = await requests.matching(`/api/posts/${POST_ID}`);
    expect(req.jsonBody).toEqual({});
  });

  it("preserves nulls — null means REMOVE, absent means leave alone", async () => {
    const requests = serveEcho();

    await updatePost(POST_ID, {
      topicTag: null,
      connectionContentOverrides: { c1: null },
    });

    const [req] = await requests.matching(`/api/posts/${POST_ID}`);
    expect(req.jsonBody).toEqual({
      topic_tag: null,
      connection_content_overrides: { c1: null },
    });
  });

  it("drops an empty socialConnectionId instead of sending \"\" as an account id", async () => {
    const requests = serveEcho();

    await createPost("hi", undefined, "");

    const [req] = await requests.matching("/api/posts");
    expect(req.jsonBody).toEqual({ content: "hi" });
  });
});

describe("listPosts", () => {
  function serveList(body: Record<string, unknown>) {
    const requests = captureRequests();
    server.use(http.get(api("/api/posts"), () => HttpResponse.json(body)));
    return requests;
  }

  it("URL-encodes every filter, including a search term with & and spaces", async () => {
    const requests = serveList({ posts: [], next_cursor: null, has_more: false });

    await listPosts("draft", 50, "cur1", "c1", "a & b", "2026-07-01", "2026-07-31");

    const [req] = await requests.matching("/api/posts");
    expect(req.searchParams).toEqual({
      limit: "50",
      status: "draft",
      cursor: "cur1",
      connection_id: "c1",
      q: "a & b",
      date_from: "2026-07-01",
      date_to: "2026-07-31",
    });
    expect(req.url).toContain("q=a+%26+b");
  });

  it("sends only the default limit when nothing else is filtered", async () => {
    const requests = serveList({ posts: [], next_cursor: null, has_more: false });

    await listPosts();

    const [req] = await requests.matching("/api/posts");
    expect(req.url.endsWith("/api/posts?limit=20")).toBe(true);
  });

  it("maps next_cursor/has_more to the camelCase pagination the callers loop on", async () => {
    serveList({ posts: [backendPost()], next_cursor: null, has_more: false });

    const page = await listPosts("draft");

    expect(page.nextCursor).toBeNull();
    expect(page.hasMore).toBe(false);
    expect(page.posts).toHaveLength(1);
  });
});

describe("deleteAllPostsByStatus", () => {
  it("scopes the bulk delete to one status — an unscoped call would wipe every post", async () => {
    const requests = captureRequests();
    server.use(http.delete(api("/api/posts"), () => new HttpResponse(null, { status: 204 })));

    await deleteAllPostsByStatus("archived");

    const [req] = await requests.matching("/api/posts");
    expect(req.method).toBe("DELETE");
    expect(req.searchParams).toEqual({ status: "archived" });
  });
});

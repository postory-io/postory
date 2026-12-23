/**
 * `sessions.transformSessionDetail` and the two request-shape contracts around
 * it. The transformer is module-private, so it is exercised through `getSession`
 * — which is also how the app reaches it.
 *
 * `isOwner` is the one field with a security-shaped default: a shared session
 * read by a non-owner must arrive as `isOwner: false`, and the `?? true`
 * fallback exists only for older payloads that omit the key entirely.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { setLimitErrorHandler } from "./api";
import { deleteSessionPost, getSession, sendMessage } from "./sessions";

import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

const SESSION_ID = "5e551011-0000-4000-8000-000000000001";

/** The full wire shape `GET /api/sessions/{id}` returns. Written by hand. */
function wireSessionDetail(overrides: Record<string, unknown> = {}) {
  return {
    id: SESSION_ID,
    created_at: "2026-07-15T10:30:00Z",
    messages: [
      {
        type: "user",
        content: "write me a post",
        timestamp: "2026-07-15T10:30:01Z",
      },
      {
        type: "post",
        content: "here you go",
        timestamp: "2026-07-15T10:30:05Z",
        generated_post: { post: "hello world" },
        tool_name: "generate_post",
        kb_sources: [
          { source_id: "kb1", title: "Brand voice", url: null, tags: ["voice"] },
        ],
      },
    ],
    latest_post: { post: "hello world" },
    posts: [
      {
        id: "sp1",
        post: "hello world",
        parts: null,
        is_thread: false,
        created_at: "2026-07-15T10:30:05Z",
        updated_at: "2026-07-15T10:30:05Z",
        archived_at: null,
        parent_id: null,
        model: "gpt",
        db_post_id: null,
        topic_tag: null,
        community_id: null,
        share_with_followers: false,
        is_ghost: true,
        social_connection_id: "c1",
        content_platform: "x",
        per_connection_settings: { c1: { content_override: "override" } },
      },
    ],
    archived_posts: [],
    selected_post_id: "sp1",
    parsed_content: null,
    web_search_result: null,
    web_search_sources: null,
    kb_sources: [{ source_id: "kb1", title: "Brand voice", url: null, tags: ["voice"] }],
    mode: { slug: "casual", name: "Casual", description: "loose" },
    post_type: { slug: "tip", name: "Tip" },
    model: { slug: "gpt", name: "GPT" },
    char_limit: 280,
    languages: [{ slug: "en", name: "English" }],
    social_connection_id: "c1",
    social_connection_platform: "x",
    social_connection_username: "tester",
    social_connection_avatar_url: null,
    is_owner: false,
    owner_name: "Alice",
    owner_avatar_url: null,
    studio_source: "idea",
    surface: "posts",
    ...overrides,
  };
}

function serveSession(body: Record<string, unknown>) {
  server.use(http.get(api(`/api/sessions/${SESSION_ID}`), () => HttpResponse.json(body)));
}

describe("transformSessionDetail", () => {
  it("maps the whole payload, including per-message sources", async () => {
    serveSession(wireSessionDetail());

    const detail = await getSession(SESSION_ID);

    expect(detail).toEqual({
      id: SESSION_ID,
      title: null,
      createdAt: "2026-07-15T10:30:00Z",
      createdVia: null,
      toolConnectorsAvailable: false,
      nextAttachmentN: null, // the next chat file number, none sent here
      restore: null, // no restore notice
      messages: [
        {
          type: "user",
          content: "write me a post",
          timestamp: "2026-07-15T10:30:01Z",
          generatedPost: undefined,
          toolName: undefined,
          kbSources: undefined,
          accountSources: undefined,
          cards: undefined,
        },
        {
          type: "post",
          content: "here you go",
          timestamp: "2026-07-15T10:30:05Z",
          generatedPost: { post: "hello world" },
          toolName: "generate_post",
          kbSources: [
            { sourceId: "kb1", title: "Brand voice", url: null, tags: ["voice"] },
          ],
          accountSources: undefined,
          cards: undefined,
        },
      ],
      latestPost: { post: "hello world" },
      posts: [
        {
          id: "sp1",
          post: "hello world",
          parts: null,
          isThread: false,
          createdAt: "2026-07-15T10:30:05Z",
          updatedAt: "2026-07-15T10:30:05Z",
          archivedAt: null,
          parentId: null,
          partDelays: null,
          model: "gpt",
          dbPostId: null,
          savedDraftId: null,
          accountsCleared: false,
          topicTag: null,
          communityId: null,
          shareWithFollowers: false,
          isGhost: true,
          socialConnectionId: "c1",
          contentPlatform: "x",
          mediaRev: 0,
          perConnectionSettings: {
            c1: {
              contentOverride: "override",
              topicTag: null,
              communityId: null,
              shareWithFollowers: true,
              isGhost: false,
            },
          },
        },
      ],
      archivedPosts: [],
      selectedPostId: "sp1",
      selectedPostIds: ["sp1"], // an older server's one selected post, as the list
      parsedContent: null,
      webSearchResult: null,
      webSearchSources: null,
      kbSources: [
        { sourceId: "kb1", title: "Brand voice", url: null, tags: ["voice"] },
      ],
      surface: "posts",
      mode: { slug: "casual", name: "Casual", description: "loose" },
      postType: { slug: "tip", name: "Tip" },
      model: { slug: "gpt", name: "GPT" },
      charLimit: 280,
      languages: [{ slug: "en", name: "English" }],
      socialConnectionId: "c1",
      // An older chat with no account list holds only its main account.
      socialConnectionIds: ["c1"],
      postsConnectionIds: [], // none in the payload
      socialConnectionPlatform: "x",
      socialConnectionUsername: "tester",
      socialConnectionAvatarUrl: null,
      isOwner: false,
      ownerName: "Alice",
      ownerAvatarUrl: null,
      publishOutcomes: null, // none in the payload (an older server)
      boardConnectors: null, // an owner's read (or an older server): none
      boardCovers: null,
      unsentMessage: null,
      unsentReason: null,
      unsentCapture: null,
      studioSource: "idea",
      archiveOffer: null,
    });
  });

  // An admin's read gives each card the owner's media on its post; the owner's read none.
  it("puts a read-only read's board media on each card by the post it reads", async () => {
    const image = { id: "m1", public_url: "https://cdn/m1.png", media_type: "image", mime_type: "image/png",
      file_size: 1, file_name: "m1.png", status: "uploaded", position: 0, uploaded_at: null, expires_at: null };
    const row = { id: "row-1", post_id: "draft-1", social_connection_id: "c1", scheduled_at: "2031-01-01T09:00:00Z",
      status: "pending", post_content: "one", post_parts: [], created_at: "2026-07-15T10:30:00Z" };
    const raw = wireSessionDetail({ is_owner: false, board_media: [
      { post_id: "draft-1", media: [image], content: "one", part_media: [image],
        segments: [{ id: "seg-2", content: "two", media: [] }], scheduled_posts: [row] },
      { post_id: "shadow-1", media: [], content: "", part_media: [], segments: [] },
    ] });
    const base = (raw.posts as Record<string, unknown>[])[0];
    (raw as Record<string, unknown>).posts = [
      { ...base, id: "sp1", db_post_id: "shadow-1", saved_draft_id: "draft-1" }, // a saved card reads its draft
      { ...base, id: "sp2", db_post_id: "shadow-9" }, // none read for it
    ];
    serveSession(raw);

    const [saved, unread] = (await getSession(SESSION_ID)).posts;
    expect(saved.readOnlyMedia).toEqual({ media: [image], parts: [
      { content: "one", media: [image] }, { segmentId: "seg-2", content: "two", delaySeconds: null, media: [] }] });
    expect(unread.readOnlyMedia).toEqual({ media: [], parts: null });
    // Its delivery rows are its saved draft's, as the card's own read takes them.
    expect(saved.readOnlyDeliveries?.map((r) => [r.id, r.status, r.socialConnectionId])).toEqual([["row-1", "pending", "c1"]]);
    expect(unread.readOnlyDeliveries).toEqual([]);

    serveSession(wireSessionDetail());
    const owners = (await getSession(SESSION_ID)).posts[0];
    expect(owners).not.toHaveProperty("readOnlyMedia");
    expect(owners).not.toHaveProperty("readOnlyDeliveries");
  });

  // An admin's read carries the owner's YouTube covers (their library read is the owner's); the owner's read none.
  it("gives a read-only read the owner's cover files", async () => {
    const cover = { id: "f1", url: "https://cdn/f1.jpg", file_name: "f1.jpg" };
    serveSession(wireSessionDetail({ is_owner: false, board_covers: [cover] }));
    expect((await getSession(SESSION_ID)).boardCovers).toEqual([cover]);
    serveSession(wireSessionDetail());
    expect((await getSession(SESSION_ID)).boardCovers).toBeNull();
  });

  // An admin's read names the cards' accounts by the owner's connections; the owner's read none.
  it("gives a read-only read the owner's accounts as display-only connectors", async () => {
    serveSession(wireSessionDetail({ is_owner: false, board_connections: [
      { id: "c1", platform: "x", platform_user_id: "u1", platform_username: "owner", platform_display_name: "Owner",
        platform_avatar_url: "https://cdn/a.png", verified_type: "blue" },
    ] }));
    const [owner] = (await getSession(SESSION_ID)).boardConnectors ?? [];
    expect(owner).toMatchObject({ id: "c1", platform: "x", platform_username: "owner", platform_display_name: "Owner",
      platform_avatar_url: "https://cdn/a.png", verified_type: "blue", bio: null, processing_status: null });

    serveSession(wireSessionDetail());
    expect((await getSession(SESSION_ID)).boardConnectors).toBeNull();
  });

  it("carries each account's stored post type, and only a named one", async () => {
    const raw = wireSessionDetail();
    (raw.posts[0] as Record<string, unknown>).per_connection_settings = {
      ig: { post_type: "reel", share_to_feed: true },
      ig2: { post_type: null },
      c1: { content_override: "override" },
    };
    serveSession(raw);

    const settings = (await getSession(SESSION_ID)).posts[0].perConnectionSettings;

    expect(settings?.ig?.postType).toBe("reel");
    expect(settings?.ig2).not.toHaveProperty("postType");
    expect(settings?.c1).not.toHaveProperty("postType");
  });

  it("carries each account's network settings for its card", async () => {
    const raw = wireSessionDetail();
    (raw.posts[0] as Record<string, unknown>).per_connection_settings = {
      yt: { title: "AI title", tags: ["ai"], privacy_status: "public" },
      c1: { content_override: "override", topic_tag: "news" },
    };
    serveSession(raw);

    const settings = (await getSession(SESSION_ID)).posts[0].perConnectionSettings;

    expect(settings?.yt?.networkSettings).toEqual({ title: "AI title", tags: ["ai"], privacy_status: "public" });
    expect(settings?.c1).not.toHaveProperty("networkSettings");
  });

  it("turns absent post collections into empty arrays", async () => {
    const raw = wireSessionDetail();
    delete (raw as Record<string, unknown>).posts;
    delete (raw as Record<string, unknown>).archived_posts;
    serveSession(raw);

    const detail = await getSession(SESSION_ID);

    expect(detail.posts).toEqual([]);
    expect(detail.archivedPosts).toEqual([]);
  });

  it("defaults isOwner to true only when the backend omits the field entirely", async () => {
    const raw = wireSessionDetail();
    delete (raw as Record<string, unknown>).is_owner;
    serveSession(raw);

    await expect(getSession(SESSION_ID)).resolves.toMatchObject({ isOwner: true });

    serveSession(wireSessionDetail({ is_owner: false }));
    await expect(getSession(SESSION_ID)).resolves.toMatchObject({ isOwner: false });
  });

  it("keeps null dropdowns as null rather than inventing {} / []", async () => {
    serveSession(wireSessionDetail({ mode: null, languages: null }));

    const detail = await getSession(SESSION_ID);

    expect(detail.mode).toBeNull();
    expect(detail.languages).toBeNull();
  });

  it("carries several selected posts as the list, the single key then null", async () => {
    serveSession(wireSessionDetail({ selected_post_id: null, selected_post_ids: ["sp1", "sp2"] }));
    const detail = await getSession(SESSION_ID);
    expect(detail.selectedPostId).toBeNull();
    expect(detail.selectedPostIds).toEqual(["sp1", "sp2"]);
    serveSession(wireSessionDetail({ selected_post_id: null }));
    expect((await getSession(SESSION_ID)).selectedPostIds).toEqual([]);
  });

  it("keeps the id of a message no turn wrote", async () => {
    server.use(http.get(api(`/api/sessions/${SESSION_ID}`), () => HttpResponse.json(wireSessionDetail({
      messages: [{ id: "image:g1", type: "agent", content: "New image on post 1.", timestamp: "2026-12-01T10:30:01Z" }],
    }))));
    expect((await getSession(SESSION_ID)).messages[0].id).toBe("image:g1");
  });
});

describe("sendMessage", () => {
  it("sends the browser timezone and suppresses the global upgrade dialog (chat shows its own notice)", async () => {
    const seen = vi.fn();
    setLimitErrorHandler(seen);
    const requests = captureRequests();
    server.use(
      http.post(api(`/api/sessions/${SESSION_ID}/messages`), () =>
        HttpResponse.json({ detail: { code: "credit_limit" } }, { status: 429 }),
      ),
    );

    await expect(sendMessage(SESSION_ID, { message: "hi" })).rejects.toBeTruthy();

    const [req] = await requests.matching(`/api/sessions/${SESSION_ID}/messages`);
    const body = req.jsonBody as { timezone?: string };
    expect(typeof body.timezone).toBe("string");
    expect(body.timezone).not.toBe("");
    expect(seen).not.toHaveBeenCalled();
    setLimitErrorHandler(null);
  });
});

describe("deleteSessionPost", () => {
  it.each([
    [true, { hard: "true" }],
    [undefined, {}],
  ])("passes hard=%s as %o — a hard delete is unrecoverable", async (hard, expected) => {
    const requests = captureRequests();
    server.use(
      http.delete(api(`/api/sessions/${SESSION_ID}/posts/sp1`), () =>
        HttpResponse.json(wireSessionDetail()),
      ),
    );

    await deleteSessionPost(SESSION_ID, "sp1", hard);

    const [req] = await requests.matching(`/api/sessions/${SESSION_ID}/posts/sp1`);
    expect(req.searchParams).toEqual(expected);
  });
});

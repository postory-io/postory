/**
 *
 * `transformSessionDetail` maps ~30 fields with `??` defaults and no runtime
 * validation. Two of them are security-adjacent: `is_owner` gates the read-only
 * mode on a shared session, and `share_with_followers` is a privacy setting —
 * both default to `true` when the key is missing, so an explicit `false` that
 * fails to round-trip silently opens something up.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { getSession, sendMessage, updateSessionPost } from "@/services/sessions";

import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { AT_DATE, backendIso, backendIsoMicro } from "@/test/support/time";

// These are multi-request integration cases and the whole FE suite runs its
// files in parallel; the 5 s default trips on a loaded machine long before any
// of them is genuinely slow. Raised per FILE (not in vitest.config.mts, which is
// shared) so a real hang still fails rather than hanging the run.
vi.setConfig({ testTimeout: 30_000 });

const KB_SOURCE = {
  source_id: "kb-1",
  title: "Postory brand voice",
  url: "https://postory.io/docs/voice",
  tags: ["brand", "voice"],
};

function wireSessionPost(overrides: Record<string, unknown> = {}) {
  return {
    id: "sp-1",
    post: "part one",
    parts: ["part one", "part two"],
    is_thread: true,
    created_at: backendIso(AT_DATE),
    updated_at: backendIsoMicro(AT_DATE),
    archived_at: null,
    parent_id: null,
    model: "gemini-flash",
    db_post_id: "db-post-1",
    topic_tag: "build-in-public",
    community_id: "1234567890",
    share_with_followers: false,
    is_ghost: true,
    social_connection_id: "conn-x",
    per_connection_settings: {
      "conn-threads": { content_override: "threads copy", share_with_followers: false },
    },
    ...overrides,
  };
}

/** A shared (read-only) session: `is_owner: false` is the whole point. */
function wireSessionDetail() {
  return {
    id: "sess-1",
    created_at: backendIso(AT_DATE),
    messages: [
      { type: "user", content: "write me a thread", timestamp: backendIso(AT_DATE) },
      {
        type: "post",
        content: "here you go",
        timestamp: backendIsoMicro(AT_DATE),
        generated_post: { post: "part one" },
        kb_sources: [KB_SOURCE],
      },
    ],
    latest_post: { post: "part one" },
    posts: [wireSessionPost()],
    archived_posts: [wireSessionPost({ id: "sp-old", archived_at: backendIso(AT_DATE), parent_id: "sp-1" })],
    selected_post_id: "sp-1",
    parsed_content: "# source doc",
    web_search_result: "summary",
    web_search_sources: ["https://example.com"],
    kb_sources: [KB_SOURCE],
    surface: "posts",
    mode: { slug: "assistant", name: "Assistant" },
    post_type: { slug: "thread", name: "Thread" },
    model: { slug: "gemini-flash", name: "Gemini Flash" },
    char_limit: 280,
    languages: [{ slug: "en", name: "English" }],
    social_connection_id: "conn-x",
    social_connection_platform: "x",
    social_connection_username: "tester",
    social_connection_avatar_url: null,
    is_owner: false,
    owner_name: "Someone Else",
    owner_avatar_url: null,
  };
}

describe("A session round-trip", () => {
  it("preserves the read-only gate and every explicit false through GET then PUT", async () => {
    const wire = wireSessionDetail();
    server.use(
      http.get(api("/api/sessions/:id"), () => HttpResponse.json(wire)),
      http.put(api("/api/sessions/:id/posts/:postId"), () => HttpResponse.json(wire)),
    );
    const requests = captureRequests();

    const session = await getSession("sess-1");

    // The shared-session gate. `?? true` means a dropped key silently grants
    // write access to someone else's session.
    expect(session.isOwner).toBe(false);
    expect(session.ownerName).toBe("Someone Else");

    expect(session.posts).toHaveLength(1);
    expect(session.archivedPosts.map((p) => p.id)).toEqual(["sp-old"]);
    const post = session.posts[0];
    expect(post.isThread).toBe(true);
    expect(post.parts).toEqual(["part one", "part two"]);
    expect(post.shareWithFollowers).toBe(false);
    expect(post.isGhost).toBe(true);
    expect(post.dbPostId).toBe("db-post-1");
    expect(post.perConnectionSettings?.["conn-threads"]).toEqual({
      contentOverride: "threads copy",
      topicTag: null,
      communityId: null,
      shareWithFollowers: false,
      isGhost: false,
    });

    expect(session.kbSources).toEqual([
      { sourceId: "kb-1", title: KB_SOURCE.title, url: KB_SOURCE.url, tags: ["brand", "voice"] },
    ]);
    expect(session.messages[1].kbSources?.[0].sourceId).toBe("kb-1");
    expect(session.messages[1].generatedPost).toEqual({ post: "part one" });
    expect(session.charLimit).toBe(280);
    expect(session.mode).toEqual({ slug: "assistant", name: "Assistant" });
    // A model no `picked` came with stays the system's.
    expect(session.model).toEqual({ slug: "gemini-flash", name: "Gemini Flash" });
    expect(session.languages).toEqual([{ slug: "en", name: "English" }]);

    const updated = await updateSessionPost("sess-1", post.id, {
      post: "part one, edited",
      parts: [
        { id: post.id, content: "part one, edited", mediaIds: [] },
        { content: "part two", mediaIds: ["m-9"] },
      ],
      topicTag: post.topicTag,
      communityId: post.communityId,
      shareWithFollowers: post.shareWithFollowers,
      isGhost: post.isGhost,
      socialConnectionId: post.socialConnectionId,
      connectionContentOverrides: { "conn-threads": "threads copy" },
    });

    const [put] = await requests.matching("/api/sessions/sess-1/posts/sp-1");
    expect(put.method).toBe("PUT");
    expect(put.jsonBody).toEqual({
      post: "part one, edited",
      parts: [
        { id: "sp-1", content: "part one, edited", media_ids: [] },
        { content: "part two", media_ids: ["m-9"] },
      ],
      topic_tag: "build-in-public",
      community_id: "1234567890",
      share_with_followers: false,
      is_ghost: true,
      social_connection_id: "conn-x",
      connection_content_overrides: { "conn-threads": "threads copy" },
    });
    expect(updated.isOwner).toBe(false);
  });

  it("omits an untouched field entirely, because a present key means 'set it'", async () => {
    server.use(http.put(api("/api/sessions/:id/posts/:postId"), () => HttpResponse.json(wireSessionDetail())));
    const requests = captureRequests();

    // `topicTag: null` clears the tag; `communityId` absent leaves it alone.
    await updateSessionPost("sess-1", "sp-1", { post: "just the copy", topicTag: null });

    const [put] = await requests.matching("/posts/sp-1");
    expect(put.jsonBody).toEqual({ post: "just the copy", topic_tag: null });
  });

  it("sends a thread part's wait, so the Studio modal's '+ wait' reaches the card's draft", async () => {
    server.use(http.put(api("/api/sessions/:id/posts/:postId"), () => HttpResponse.json(wireSessionDetail())));
    const requests = captureRequests();

    await updateSessionPost("sess-1", "sp-1", { parts: [
      { content: "one", mediaIds: [], delaySeconds: 600 },
      { id: "seg-2", content: "two", mediaIds: [], delaySeconds: 3600 },
      { content: "three", mediaIds: [], delaySeconds: null },
      { content: "four", mediaIds: [] },
    ] });

    const [put] = await requests.matching("/posts/sp-1");
    expect(put.jsonBody).toEqual({ parts: [
      { content: "one", media_ids: [] }, // part 1 waits for nothing
      { id: "seg-2", content: "two", media_ids: [], delay_seconds: 3600 },
      { content: "three", media_ids: [], delay_seconds: null },
      { content: "four", media_ids: [] }, // omitted: the stored wait stays
    ] });
  });
});

/**
 * F1 — clearing a config in an existing chat.
 *
 * `send_message_route` resolves the config from `model_fields_set`, so the two
 * halves of the sentinel have to survive `sendMessage` intact: an omitted key
 * means "leave it", an explicit `null` (`[]` for languages) means "clear it".
 * The old body spelled every empty value `undefined`, which JSON drops — so the
 * drawer's Clear buttons and the "Accounts" option changed nothing on the
 * server while the composer pill disappeared.
 */
describe("F1 — the send-message config sentinel", () => {
  function sendRoute() {
    return http.post(api("/api/sessions/:id/messages"), () =>
      HttpResponse.json({ task_id: "t1", session: wireSessionDetail() }),
    );
  }

  it("omits every config key the caller did not pass", async () => {
    server.use(sendRoute());
    const requests = captureRequests();

    // The first message after session creation: config already lives in the
    // session, so nothing about it may be re-sent — least of all a clear.
    await sendMessage("sess-1", { message: "go" });

    const [post] = await requests.matching("/api/sessions/sess-1/messages");
    expect(Object.keys(post.jsonBody as object).sort()).toEqual(["message", "timezone"]);
  });

  it("sends documents as document_ids, never in attachment_ids", async () => {
    server.use(sendRoute());
    const requests = captureRequests();

    await sendMessage("sess-1", { message: "", attachmentIds: ["p1"], documentIds: ["d1", "d2"] });

    const [post] = await requests.matching("/api/sessions/sess-1/messages");
    const body = post.jsonBody as Record<string, unknown>;
    expect(body.attachment_ids).toEqual(["p1"]);
    expect(body.document_ids).toEqual(["d1", "d2"]);
  });

  it("reads a user message's documents", async () => {
    const base = wireSessionDetail();
    const wire = { ...base, messages: [{ ...base.messages[0], documents: [
      { id: "d1", n: 1, name: "brief.pdf", pages: 12, chars: 900, expired: false },
      { id: "d2", n: 2, name: "notes.md", chars: 0, expired: true },
    ] }, base.messages[1]] };
    server.use(http.get(api("/api/sessions/:id"), () => HttpResponse.json(wire)));

    const session = await getSession("sess-1");
    expect(session.messages[0].documents).toEqual([
      { id: "d1", n: 1, name: "brief.pdf", pages: 12, chars: 900, expired: false },
      { id: "d2", n: 2, name: "notes.md", pages: null, chars: 0, expired: true },
    ]);
    expect(session.messages[1].documents).toBeUndefined();
  });

  it("sends the UI language the page is shown in", async () => {
    server.use(sendRoute());
    const requests = captureRequests();
    // IntlProvider keeps <html lang> on the locale shown; the Studio writer uses
    // it to break a Ukrainian/Russian tie.
    document.documentElement.lang = "de";
    try {
      await sendMessage("sess-1", { message: "write one post about tea" });
    } finally {
      document.documentElement.lang = "";
    }

    const [post] = await requests.matching("/api/sessions/sess-1/messages");
    expect((post.jsonBody as Record<string, unknown>).ui_locale).toBe("de");
  });

  it("sends an explicit null / [] for each cleared value", async () => {
    server.use(sendRoute());
    const requests = captureRequests();

    await sendMessage("sess-1", {
      message: "go",
      postType: null,
      charLimit: null,
      languages: [],
      socialConnectionId: null,
    });

    const [post] = await requests.matching("/api/sessions/sess-1/messages");
    const body = post.jsonBody as Record<string, unknown>;
    expect(body.post_type).toBeNull();
    expect(body.char_limit).toBeNull();
    expect(body.languages).toEqual([]);
    // Was `data.socialConnectionId || undefined` — null and "unchanged" were
    // the same request, so "Accounts" never unbound the session.
    expect(body).toHaveProperty("social_connection_id", null);
  });

  it("keeps a picked session model picked, both ways", async () => {
    server.use(http.get(api("/api/sessions/:id"), () =>
      HttpResponse.json({ ...wireSessionDetail(), model: { slug: "opus", name: "Opus", picked: true } })));
    const session = await getSession("sess-1");
    expect(session.model).toEqual({ slug: "opus", name: "Opus", picked: true });

    server.use(sendRoute());
    const requests = captureRequests();
    await sendMessage("sess-1", { message: "go", model: session.model ?? undefined });
    const [post] = await requests.matching("/api/sessions/sess-1/messages");
    expect(post.jsonBody).toMatchObject({ model: { slug: "opus", name: "Opus", picked: true } });
  });

  it("passes set values through unchanged", async () => {
    server.use(sendRoute());
    const requests = captureRequests();

    await sendMessage("sess-1", {
      message: "go",
      model: { slug: "grok", name: "Grok" },
      postType: { slug: "thread", name: "Thread" },
      charLimit: 280,
      languages: [{ slug: "uk", name: "Ukrainian" }],
      socialConnectionId: "conn-x",
    });

    const [post] = await requests.matching("/api/sessions/sess-1/messages");
    expect(post.jsonBody).toMatchObject({
      message: "go",
      model: { slug: "grok", name: "Grok" },
      post_type: { slug: "thread", name: "Thread" },
      char_limit: 280,
      languages: [{ slug: "uk", name: "Ukrainian" }],
      social_connection_id: "conn-x",
    });
  });

  it("carries a post video's Edit: the post and the video the new clip replaces", async () => {
    server.use(sendRoute());
    const requests = captureRequests();

    await sendMessage("sess-1", {
      message: "Make a video: she waves",
      videoDefaults: { model: "xai/grok-imagine-video", durationS: 6, replacePostId: "sp2", replaceMediaId: "m2" },
    });

    const [post] = await requests.matching("/api/sessions/sess-1/messages");
    expect((post.jsonBody as { video_defaults: unknown }).video_defaults).toEqual({
      model: "xai/grok-imagine-video", duration_s: 6, replace_post_id: "sp2", replace_media_id: "m2",
    });
  });
});

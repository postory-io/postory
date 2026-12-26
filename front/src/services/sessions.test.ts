/**
 * `transformSessionDetail` is a WHITELIST: a key the backend sends and the
 * function does not name is dropped — no error, no warning, and no type
 * complaint, because the return type is decided by the object literal rather
 * than by what arrived over the wire. This pins that behaviour.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";

import { getSession } from "./sessions";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";

/** A backend session payload with every required key, shaped as FastAPI serializes it. */
function backendDetail(overrides: Record<string, unknown> = {}) {
  return {
    id: SESSION_ID,
    created_at: "2026-09-20T10:00:00Z",
    messages: [],
    latest_post: null,
    posts: [],
    archived_posts: [],
    selected_post_id: null,
    parsed_content: null,
    web_search_result: null,
    web_search_sources: null,
    kb_sources: null,
    mode: null,
    post_type: null,
    model: null,
    char_limit: null,
    languages: null,
    social_connection_id: null,
    social_connection_platform: null,
    social_connection_username: null,
    social_connection_avatar_url: null,
    is_owner: true,
    owner_name: null,
    owner_avatar_url: null,
    surface: "posts",
    ...overrides,
  };
}

function serve(detail: Record<string, unknown>) {
  server.use(http.get(api(`/api/sessions/${SESSION_ID}`), () => HttpResponse.json(detail)));
}

describe("transformSessionDetail", () => {
  it("silently drops a field nobody mapped — the failure mode these tests guard against", async () => {
    serve(backendDetail({ some_new_backend_field: "never reaches the UI" }));

    const session = await getSession(SESSION_ID);

    // Not a wish: a statement of how this layer behaves. Add the field to
    // `transformSessionDetail` in the same change that adds it to the API.
    expect(session).not.toHaveProperty("some_new_backend_field");
    expect(session).not.toHaveProperty("someNewBackendField");
  });
});

it("carries canonical part waits through the session API transformer", async () => {
  server.use(http.get(api(`/api/sessions/${SESSION_ID}`), () => HttpResponse.json(backendDetail({
    posts: [{ id: "timed", post: "Root", parts: ["Root", "Reply"], part_delays: [null, 600], is_thread: true }],
  }))))
  const detail = await getSession(SESSION_ID)
  expect(detail.posts[0].partDelays).toEqual([null, 600])
})

it("moves a post's mediaRev when an AI video has landed on it, so its card reads its media again", async () => {
  const video = (media: string | null) => ({
    type: "ai", content: "", timestamp: "2026-09-20T10:01:00Z",
    cards: [{ kind: "video", video: {
      prompt: "x", model: "m", aspect: "1:1", duration_s: 1, target: "post", session_post_id: "p1",
      placed_on: media ? [{ session_post_id: "p1", number: 1, media_id: media }] : [],
    } }],
  });
  const posts = [{ id: "p1", post: "One", media_rev: 2 }, { id: "p2", post: "Two", media_rev: 2 }];
  const revs = async (media: string | null) => {
    serve(backendDetail({ posts, messages: [video(media)] }));
    return (await getSession(SESSION_ID)).posts.map((p) => p.mediaRev);
  };
  expect(await revs(null)).toEqual([2, 2]);
  const [first, other] = await revs("e2d5296f-0000-4000-8000-000000000000");
  expect([first === 2, other]).toEqual([false, 2]);
  // A new one in its place: as many videos as before, another file.
  expect((await revs("d252dd0a-0000-4000-8000-000000000000"))[0]).not.toBe(first);
});

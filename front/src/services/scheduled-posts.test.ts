/**
 * `scheduled-posts.ts` — the 200-vs-202 cancel envelope, the delivery-plan
 * mutation body, and the `!= null` gates that decide whether a filter is sent.
 *
 * `PATCH /api/v1/scheduled-posts/{id}` is polymorphic: 200 with a flat row
 * normally, 202 with `{detail, scheduled_post}` when the row is already
 * `publishing` (back/app/api/routes/scheduled_posts.py). Only
 * `cancelScheduledPost` discriminates — see the pinned regression below.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { CALENDAR_POSTS_ADDED } from "@/lib/calendarFeedEvents";

import { ApiError } from "./api";
import {
  cancelScheduledPost,
  createScheduledPosts,
  getScheduledPost,
  listScheduledPosts,
  updateDeliveryPlan,
  updateScheduledPost,
} from "./scheduled-posts";

import { backendScheduledPost } from "@/test/factories/backend";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

const SP_ID = "5ced0000-0000-4000-8000-000000000001";
const POST_ID = "9051d000-0000-4000-8000-000000000002";
const PATCH_PATH = `/api/v1/scheduled-posts/${SP_ID}`;

function servePatch(body: object, status = 200) {
  const requests = captureRequests();
  server.use(
    http.patch(api(PATCH_PATH), () => HttpResponse.json(body as Record<string, unknown>, { status })),
  );
  return requests;
}

describe("transformScheduledPost (via getScheduledPost)", () => {
  function serveRow(row: object) {
    server.use(
      http.get(api(`/api/v1/scheduled-posts/${SP_ID}`), () =>
        HttpResponse.json(row as Record<string, unknown>),
      ),
    );
  }

  it("synthesises postParts from post_content when the backend omits post_parts", async () => {
    const row = backendScheduledPost({ id: SP_ID, post_content: "single post" }) as unknown as Record<string, unknown>;
    delete row.post_parts;
    serveRow(row);

    const sp = await getScheduledPost(SP_ID);

    expect(sp.postParts).toEqual(["single post"]);
  });

  it("yields an empty postParts (never [null]) when there is no content either", async () => {
    // `[null]` would render an empty first part and break `.length` checks in
    // the thread UI.
    const row = backendScheduledPost({ id: SP_ID, post_content: null }) as unknown as Record<string, unknown>;
    delete row.post_parts;
    serveRow(row);

    const sp = await getScheduledPost(SP_ID);

    expect(sp.postParts).toEqual([]);
  });

  it("reads a failure a later delivery replaced as superseded, never failed", async () => {
    serveRow({ ...backendScheduledPost({ id: SP_ID, status: "failed" }), superseded: true });
    expect((await getScheduledPost(SP_ID)).status).toBe("superseded");

    serveRow({ ...backendScheduledPost({ id: SP_ID, status: "failed" }), superseded: false });
    expect((await getScheduledPost(SP_ID)).status).toBe("failed");
  });
});

describe("cancelScheduledPost", () => {
  it("sends return_to_draft only when asked (an approved row)", async () => {
    const requests = servePatch(backendScheduledPost({ id: SP_ID, status: "cancelled" }));

    await cancelScheduledPost(SP_ID, { returnToDraft: true });
    await cancelScheduledPost(SP_ID);

    const [withFlag, plain] = await requests.matching(PATCH_PATH);
    expect(withFlag.jsonBody).toEqual({ status: "cancelled", return_to_draft: true });
    expect(plain.jsonBody).toEqual({ status: "cancelled" });
  });

  it("reports `cancelled` for the flat 200 row", async () => {
    servePatch(backendScheduledPost({ id: SP_ID, status: "cancelled" }));

    const result = await cancelScheduledPost(SP_ID);

    expect(result.outcome).toBe("cancelled");
    expect(result.scheduledPost.id).toBe(SP_ID);
    expect(result.detail).toBeUndefined();
  });

  it("reports `requested` and reads the row from INSIDE the 202 envelope", async () => {
    // Reading the envelope itself would produce `{id: undefined}` and the UI
    // would lose track of the row it just asked to cancel.
    servePatch(
      {
        detail: "Publishing already started; cancellation requested.",
        scheduled_post: backendScheduledPost({ id: SP_ID, status: "publishing", published_part_count: 2 }),
      },
      202,
    );

    const result = await cancelScheduledPost(SP_ID);

    expect(result.outcome).toBe("requested");
    expect(result.detail).toBe("Publishing already started; cancellation requested.");
    expect(result.scheduledPost.id).toBe(SP_ID);
    expect(result.scheduledPost.status).toBe("publishing");
    expect(result.scheduledPost.publishedPartCount).toBe(2);
  });

  it("rejects with ApiError on a non-cancellable status — no half-built result object", async () => {
    servePatch({ detail: "Cannot cancel a published post" }, 400);

    const err = await cancelScheduledPost(SP_ID).catch((e: unknown) => e);

    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(400);
  });
});

describe("updateScheduledPost", () => {
  it("does NOT discriminate the 202 envelope — pinned trap, do not arm it with a new caller", async () => {
    // REGRESSION PIN, not an endorsement. `cancelScheduledPost` handles both
    // shapes; this sibling runs the envelope straight through the row
    // transformer, so every field comes back undefined. Any caller that sends
    // `{status:"cancelled"}` here instead of via cancelScheduledPost silently
    // loses the row. Fix belongs in scheduled-posts.ts, not in this test.
    servePatch(
      {
        detail: "Publishing already started; cancellation requested.",
        scheduled_post: backendScheduledPost({ id: SP_ID, status: "publishing" }),
      },
      202,
    );

    const result = await updateScheduledPost(SP_ID, { status: "cancelled" });

    expect(result.id).toBeUndefined();
  });

  it("sends only the keys that were provided — an undefined scheduledAt must not clear the date", async () => {
    const requests = servePatch(backendScheduledPost({ id: SP_ID, status: "skipped" }));

    await updateScheduledPost(SP_ID, { scheduledAt: undefined, status: "skipped" });

    const [req] = await requests.matching(PATCH_PATH);
    expect(req.jsonBody).toEqual({ status: "skipped" });
  });
});

describe("createScheduledPosts", () => {
  it("sends the entries snake_cased with the default `auto` mode", async () => {
    const requests = captureRequests();

    await createScheduledPosts(
      POST_ID,
      [
        { socialConnectionId: "c1", scheduledAt: "2026-07-20T09:00:00Z" },
        { socialConnectionId: "c2", scheduledAt: "2026-07-21T09:00:00Z" },
      ],
      "composer",
    );

    const [req] = await requests.matching("/api/v1/scheduled-posts/");
    expect(req.jsonBody).toEqual({
      post_id: POST_ID,
      entries: [
        { social_connection_id: "c1", scheduled_at: "2026-07-20T09:00:00Z" },
        { social_connection_id: "c2", scheduled_at: "2026-07-21T09:00:00Z" },
      ],
      source: "composer",
      mode: "auto",
    });
  });

  it("announces the created rows so a mounted calendar feed paints them at once", async () => {
    // The calendar reloads by re-fetching its whole loaded window; until that
    // lands a freshly scheduled post used to be invisible, which reads as "it
    // didn't save". The broadcast is what closes that gap — see
    // `lib/calendarFeedEvents.ts`.
    const row = backendScheduledPost({ post_id: POST_ID, status: "pending" });
    server.use(
      http.post(api("/api/v1/scheduled-posts/"), () =>
        HttpResponse.json({ scheduled_posts: [row], total: 1 }, { status: 201 }),
      ),
    );
    const heard: unknown[] = [];
    const onAdded = (e: Event) => heard.push((e as CustomEvent).detail);
    window.addEventListener(CALENDAR_POSTS_ADDED, onAdded);

    try {
      await createScheduledPosts(POST_ID, [
        { socialConnectionId: "c1", scheduledAt: "2026-07-20T09:00:00Z" },
      ]);
    } finally {
      window.removeEventListener(CALENDAR_POSTS_ADDED, onAdded);
    }

    expect(heard).toHaveLength(1);
    expect((heard[0] as { id: string }[])[0]).toMatchObject({
      type: "post",
      id: row.id,
      status: "pending",
    });
  });
});

describe("updateDeliveryPlan", () => {
  it("omits undefined keys from an update entry so the backend leaves those fields alone", async () => {
    const requests = captureRequests();

    await updateDeliveryPlan(POST_ID, {
      create: [{ socialConnectionId: "c1", scheduledAt: "2026-07-20T09:00:00Z", mode: "auto" }],
      update: [
        { scheduledPostId: "sp-a", scheduledAt: "2026-07-22T09:00:00Z" },
        { scheduledPostId: "sp-b", mode: "reminder" },
      ],
      removeIds: ["sp-c"],
      source: "composer",
    });

    const [req] = await requests.matching(`/api/v1/scheduled-posts/plans/${POST_ID}`);
    expect(req.jsonBody).toEqual({
      create: [
        { social_connection_id: "c1", scheduled_at: "2026-07-20T09:00:00Z", mode: "auto" },
      ],
      update: [
        { scheduled_post_id: "sp-a", scheduled_at: "2026-07-22T09:00:00Z" },
        { scheduled_post_id: "sp-b", mode: "reminder" },
      ],
      remove_ids: ["sp-c"],
      source: "composer",
    });
  });

  it("maps removed_ids to removedIds and transforms the surviving rows", async () => {
    server.use(
      http.put(api(`/api/v1/scheduled-posts/plans/${POST_ID}`), () =>
        HttpResponse.json({
          scheduled_posts: [backendScheduledPost({ id: SP_ID, post_id: POST_ID })],
          removed_ids: ["sp-c"],
        }),
      ),
    );

    const result = await updateDeliveryPlan(POST_ID, {
      create: [],
      update: [],
      removeIds: ["sp-c"],
      source: "composer",
    });

    expect(result.removedIds).toEqual(["sp-c"]);
    expect(result.scheduledPosts[0].postId).toBe(POST_ID);
  });
});

describe("listScheduledPosts", () => {
  it("requests the bare collection URL with no dangling `?` when unfiltered", async () => {
    const requests = captureRequests();

    await listScheduledPosts();

    const [req] = await requests.matching("/api/v1/scheduled-posts");
    // No trailing slash: the dev front 308-redirects the slashed form.
    expect(req.url.endsWith("/api/v1/scheduled-posts")).toBe(true);
  });

  it("sends limit=0 — the gate is `!= null`, and 0 is a meaningful request", async () => {
    const requests = captureRequests();

    await listScheduledPosts({ limit: 0 });

    const [req] = await requests.matching("/api/v1/scheduled-posts");
    expect(req.searchParams).toEqual({ limit: "0" });
  });
});

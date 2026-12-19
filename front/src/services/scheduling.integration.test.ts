/**
 *
 * Scheduling is where a parse mistake costs a user a published post: the cancel
 * envelope is polymorphic (200 flat row vs 202 `{detail, scheduled_post}`) and
 * the delivery plan is a single atomic PUT. (I11–I12 tested the tasks history,
 * removed with calendar tasks)
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { cancelScheduledPost, updateDeliveryPlan } from "@/services/scheduled-posts";

import { backendScheduledPost } from "@/test/factories/backend";
import { plainDetailError } from "@/test/factories/errors";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { backendIso, AT_DATE } from "@/test/support/time";

// These are multi-request integration cases and the whole FE suite runs its
// files in parallel; the 5 s default trips on a loaded machine long before any
// of them is genuinely slow. Raised per FILE (not in vitest.config.mts, which is
// shared) so a real hang still fails rather than hanging the run.
vi.setConfig({ testTimeout: 30_000 });

describe("The delivery plan is one atomic mutation", () => {
  const plan = {
    create: [
      { socialConnectionId: "conn-x", scheduledAt: "2026-07-20T09:00:00Z", mode: "auto" as const },
      { socialConnectionId: "conn-th", scheduledAt: "2026-07-20T18:00:00Z", mode: "reminder" as const },
    ],
    update: [{ scheduledPostId: "sp-keep", scheduledAt: "2026-07-21T09:00:00Z" }],
    removeIds: ["sp-drop"],
    source: "composer",
  };

  it("sends one PUT carrying every add, change and removal, and maps the reply back", async () => {
    server.use(
      http.put(api("/api/v1/scheduled-posts/plans/:postId"), () =>
        HttpResponse.json({
          scheduled_posts: [
            backendScheduledPost({ id: "sp-new-1", social_connection_id: "conn-x", mode: "auto" }),
            backendScheduledPost({
              id: "sp-new-2",
              social_connection_id: "conn-th",
              mode: "reminder",
              social_connection_platform: "threads",
            }),
            backendScheduledPost({ id: "sp-keep", scheduled_at: "2026-07-21T09:00:00Z" }),
          ],
          removed_ids: ["sp-drop"],
        }),
      ),
    );
    const requests = captureRequests();

    const result = await updateDeliveryPlan("post-1", plan);

    expect(await requests.count("/api/v1/scheduled-posts/plans/post-1")).toBe(1);
    const [put] = await requests.matching("/plans/post-1");
    expect(put.jsonBody).toEqual({
      create: [
        { social_connection_id: "conn-x", scheduled_at: "2026-07-20T09:00:00Z", mode: "auto" },
        { social_connection_id: "conn-th", scheduled_at: "2026-07-20T18:00:00Z", mode: "reminder" },
      ],
      // `mode` was not touched, so it must be ABSENT rather than null — the
      // backend treats a present key as "set it".
      update: [{ scheduled_post_id: "sp-keep", scheduled_at: "2026-07-21T09:00:00Z" }],
      remove_ids: ["sp-drop"],
      source: "composer",
    });
    expect(result.removedIds).toEqual(["sp-drop"]);
    expect(result.scheduledPosts.map((s) => s.id)).toEqual(["sp-new-1", "sp-new-2", "sp-keep"]);
    expect(result.scheduledPosts[1].mode).toBe("reminder");
    expect(result.scheduledPosts[1].socialConnectionPlatform).toBe("threads");
  });

  it("rejects a conflicting plan whole, so a half-applied schedule can never be rendered", async () => {
    server.use(
      http.put(api("/api/v1/scheduled-posts/plans/:postId"), () =>
        plainDetailError("This schedule was changed elsewhere", 409),
      ),
    );
    const requests = captureRequests();

    const err = await updateDeliveryPlan("post-1", plan).catch((e) => e);

    expect(err).toBeInstanceOf(Error);
    expect((err as { status: number }).status).toBe(409);
    // No partial result to merge, and no replay of a write.
    expect(await requests.count("/plans/post-1")).toBe(1);
  });
});

describe("Cancelling mid-publish", () => {
  it("reports `requested` and still carries the real row, so the card can show 'cancelling'", async () => {
    const row = backendScheduledPost({
      id: "sp-publishing",
      status: "publishing",
      cancel_requested_at: backendIso(AT_DATE),
      published_part_count: 2,
      platform_post_ids: ["1", "2"],
      is_thread: true,
    });
    server.use(
      http.patch(api("/api/v1/scheduled-posts/:id"), () =>
        HttpResponse.json(
          { detail: "Publishing already started; cancellation requested.", scheduled_post: row },
          { status: 202 },
        ),
      ),
    );

    const result = await cancelScheduledPost("sp-publishing");

    expect(result.outcome).toBe("requested");
    expect(result.scheduledPost.id).toBe("sp-publishing"); // NOT undefined
    expect(result.scheduledPost.status).toBe("publishing");
    expect(result.scheduledPost.publishedPartCount).toBe(2);
    expect(result.detail).toBe("Publishing already started; cancellation requested.");
  });

  it("reports `cancelled` for the flat 200 row", async () => {
    server.use(
      http.patch(api("/api/v1/scheduled-posts/:id"), ({ params }) =>
        HttpResponse.json(backendScheduledPost({ id: String(params.id), status: "cancelled" })),
      ),
    );

    const result = await cancelScheduledPost("sp-pending");

    expect(result.outcome).toBe("cancelled");
    expect(result.scheduledPost.id).toBe("sp-pending");
    expect(result.detail).toBeUndefined();
  });
});

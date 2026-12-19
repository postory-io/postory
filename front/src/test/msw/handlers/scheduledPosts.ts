/**
 * Scheduled posts + the delivery-plan mutation endpoint.
 *
 * `PATCH /:id` has two response shapes — the plain row, and a
 * `{detail, scheduled_post}` envelope when cancellation was only REQUESTED
 * because publishing had already started. Both are served here; the second is
 * the one components forget.
 */
import { http, HttpResponse } from "msw";

import { api } from "../base";
import { backendScheduledPost, type WireScheduledPost } from "../../factories/backend";
import { backendIso, AT_DATE } from "../../support/time";
import { uuid } from "../../support/ids";

export interface ScheduledPostHandlerOptions {
  rows?: WireScheduledPost[];
  total?: number;
  /** When true, PATCH ?cancel returns the `requested` envelope instead of the row. */
  cancelAlreadyPublishing?: boolean;
}

export function scheduledPostHandlers({
  rows = [],
  total,
  cancelAlreadyPublishing = false,
}: ScheduledPostHandlerOptions = {}) {
  return [
    http.get(api("/api/v1/scheduled-posts"), () =>
      HttpResponse.json({ scheduled_posts: rows, total: total ?? rows.length }),
    ),
    http.get(api("/api/v1/scheduled-posts/status/failed"), () =>
      HttpResponse.json({
        scheduled_posts: rows.filter((r) => r.status === "failed"),
        total: rows.filter((r) => r.status === "failed").length,
      }),
    ),
    http.post(api("/api/v1/scheduled-posts/"), async ({ request }) => {
      const body = (await request.json()) as {
        post_id?: string;
        entries?: { social_connection_id: string; scheduled_at: string }[];
      };
      const created = (body.entries ?? []).map((e) =>
        backendScheduledPost({
          post_id: body.post_id ?? uuid(),
          social_connection_id: e.social_connection_id,
          scheduled_at: e.scheduled_at,
        }),
      );
      return HttpResponse.json({ scheduled_posts: created, total: created.length }, { status: 201 });
    }),
    http.put(api("/api/v1/scheduled-posts/plans/:postId"), async ({ request, params }) => {
      const body = (await request.json()) as {
        create?: { social_connection_id: string; scheduled_at: string; mode: "auto" | "reminder" }[];
        update?: { scheduled_post_id: string; scheduled_at?: string; mode?: "auto" | "reminder" }[];
        remove_ids?: string[];
      };
      const created = (body.create ?? []).map((e) =>
        backendScheduledPost({
          post_id: String(params.postId),
          social_connection_id: e.social_connection_id,
          scheduled_at: e.scheduled_at,
          mode: e.mode,
        }),
      );
      const updated = (body.update ?? []).map((e) =>
        backendScheduledPost({
          id: e.scheduled_post_id,
          post_id: String(params.postId),
          ...(e.scheduled_at ? { scheduled_at: e.scheduled_at } : {}),
          ...(e.mode ? { mode: e.mode } : {}),
        }),
      );
      return HttpResponse.json({
        scheduled_posts: [...created, ...updated],
        removed_ids: body.remove_ids ?? [],
      });
    }),
    http.patch(api("/api/v1/scheduled-posts/:id"), async ({ request, params }) => {
      const body = (await request.json()) as { status?: string; scheduled_at?: string; mode?: string };
      const row = backendScheduledPost({
        id: String(params.id),
        ...(body.status ? { status: body.status } : {}),
        ...(body.scheduled_at ? { scheduled_at: body.scheduled_at } : {}),
        ...(body.mode ? { mode: body.mode as "auto" | "reminder" } : {}),
      });
      if (cancelAlreadyPublishing && body.status === "cancelled") {
        return HttpResponse.json({
          detail: "Publishing already started; cancellation requested.",
          scheduled_post: { ...row, status: "publishing", cancel_requested_at: backendIso(AT_DATE) },
        });
      }
      return HttpResponse.json(row);
    }),
    http.post(api("/api/v1/scheduled-posts/:id/publish-now"), ({ params }) =>
      HttpResponse.json(
        backendScheduledPost({
          id: String(params.id),
          status: "published",
          published_at: backendIso(AT_DATE),
          platform_post_url: "https://x.com/tester/status/1234567890",
        }),
      ),
    ),
    http.delete(api("/api/v1/scheduled-posts/:id"), () => new HttpResponse(null, { status: 204 })),
  ];
}

export const defaultScheduledPostHandlers = scheduledPostHandlers();

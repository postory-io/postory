/**
 * Posts, post media and the composer's assistant/publish endpoints.
 *
 * The write handlers ECHO the request body back as a saved row. That is what
 * makes them useful: a composer test asserts on what came back, which is only
 * correct if what was sent was correct.
 */
import { http, HttpResponse } from "msw";

import { api } from "../base";
import { backendPost, backendPostMedia, type WirePost } from "../../factories/backend";
import { backendIso, AT_DATE } from "../../support/time";
import { uuid } from "../../support/ids";

export interface PostHandlerOptions {
  posts?: WirePost[];
  /** `has_more` / `next_cursor` for the paginated list. */
  nextCursor?: string | null;
}

export function postHandlers({ posts = [], nextCursor = null }: PostHandlerOptions = {}) {
  return [
    http.get(api("/api/posts"), () =>
      HttpResponse.json({ posts, next_cursor: nextCursor, has_more: nextCursor !== null }),
    ),
    http.get(api("/api/posts/:id"), ({ params }) => {
      const found = posts.find((p) => p.id === params.id);
      return HttpResponse.json(found ?? backendPost({ id: String(params.id) }));
    }),
    http.post(api("/api/posts"), async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(backendPost({ ...body, id: uuid() } as Partial<WirePost>), {
        status: 201,
      });
    }),
    http.put(api("/api/posts/:id"), async ({ request, params }) => {
      const body = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(
        backendPost({ ...body, id: String(params.id), updated_at: backendIso(AT_DATE) } as Partial<WirePost>),
      );
    }),
    http.patch(api("/api/posts/:id/status"), async ({ request, params }) => {
      const body = (await request.json()) as { status?: string };
      return HttpResponse.json(backendPost({ id: String(params.id), status: body.status ?? "draft" }));
    }),
    http.post(api("/api/posts/:id/unschedule"), ({ params }) =>
      HttpResponse.json(backendPost({ id: String(params.id), status: "draft" })),
    ),
    http.delete(api("/api/posts/:id"), () => new HttpResponse(null, { status: 204 })),
    // No client review asked: every send of a saved post reads it first.
    http.get(api("/api/posts/:id/review-request"), () => HttpResponse.json({ request: null })),
    // No repeat saved: the composer reads it for every post it opens.
    http.get(api("/api/posts/:id/repeat"), ({ params }) => HttpResponse.json({
      post_id: String(params.id), interval: null, until: null, next_occurrence_at: null, source_post_id: null, warnings: [],
    })),
    http.post(api("/api/posts/:id/duplicate"), () => HttpResponse.json(backendPost(), { status: 201 })),
    http.post(api("/api/posts/session-shadow"), () => HttpResponse.json({ db_post_id: uuid() })),
    http.post(api("/api/posts/from-session"), () => HttpResponse.json(backendPost(), { status: 201 })),
    http.post(api("/api/posts/customize"), async ({ request }) => {
      const body = (await request.json()) as { content?: string };
      return HttpResponse.json({ content: body.content ?? "customized" });
    }),
    ...postMediaHandlers(),
  ];
}

export function postMediaHandlers() {
  return [
    http.get(api("/api/media-library/folders"), () => HttpResponse.json([])),
    http.get(api("/api/media-library/folders/counts"), () => HttpResponse.json({ root: 0, folders: {} })),
    http.get(api("/api/media-library/settings"), () => HttpResponse.json({ default_folder_id: null })),
    http.post(api("/api/posts/:id/media/upload"), () =>
      HttpResponse.json({
        media_id: uuid(),
        upload_url: "https://r2.test.postory/upload",
        fields: {},
      }),
    ),
    http.post(api("/api/posts/:postId/media/:mediaId/confirm"), ({ params }) =>
      HttpResponse.json(backendPostMedia({ id: String(params.mediaId), status: "uploaded" })),
    ),
    http.get(api("/api/posts/:id/media"), () => HttpResponse.json([])),
    http.delete(api("/api/posts/:postId/media/:mediaId"), () => new HttpResponse(null, { status: 204 })),
    http.post(api("/api/posts/:id/media/reorder"), async ({ request }) => {
      const body = (await request.json()) as { media_ids?: string[] };
      return HttpResponse.json(
        (body.media_ids ?? []).map((id, position) => backendPostMedia({ id, position })),
      );
    }),
  ];
}

/** The in-modal AI post editor. */
export function assistantHandlers(reply = "Tightened the hook.", newPostText = "hello, sharper") {
  return [
    http.post(api("/api/assistant/edit"), () =>
      HttpResponse.json({ reply, new_post_text: newPostText }),
    ),
  ];
}

/** The async publish pipeline (`publish now` and the batch variant). */
export function publishTaskHandlers() {
  return [
    http.post(api("/api/publish-tasks/"), () => HttpResponse.json({ task_ids: [uuid()] }, { status: 202 })),
    http.post(api("/api/publish-tasks/batch"), () =>
      HttpResponse.json({ task_ids: [uuid(), uuid()] }, { status: 202 }),
    ),
    http.get(api("/api/publish-tasks/status"), () => HttpResponse.json({ tasks: [] })),
    http.get(api("/api/publish-tasks/failures"), () => HttpResponse.json({ failures: [] })),
  ];
}

/** A post's link card (the network post cards read it): no preview data, so no card. */
export function linkPreviewHandlers() {
  return [http.get(api("/api/link-preview"), () => HttpResponse.json({ title: null, description: null, image: null }))];
}

export const defaultPostHandlers = [...postHandlers(), ...assistantHandlers(), ...publishTaskHandlers(), ...linkPreviewHandlers()];

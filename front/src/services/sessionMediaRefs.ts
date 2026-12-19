import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";

/** One media ref of a chat reply, resolved to its link (back/app/services/sessions/media_refs.py). */
export type MediaRefItem = components["schemas"]["MediaRefItem"];
type MediaRefsResponse = components["schemas"]["MediaRefsResponse"];
/** The Media file a connector ref was saved as. */
export type MediaRefSaved = components["schemas"]["MediaRefSaved"];

/** The most refs one call resolves (the server's `MAX_REFS`). */
export const MEDIA_REFS_PER_CALL = 20;

/** `GET /api/sessions/{id}/media-refs?refs=a,b`: the chat's owner only (else 404); a ref not found is absent. */
export async function resolveMediaRefs(sessionId: string, refs: string[]): Promise<MediaRefItem[]> {
  const query = new URLSearchParams({ refs: refs.join(",") });
  const body = await apiRequest<MediaRefsResponse>(
    `/api/sessions/${encodeURIComponent(sessionId)}/media-refs?${query.toString()}`,
    { method: "GET" },
  );
  return body.items ?? [];
}

/** `POST /api/sessions/{id}/media-refs/save`: a connector file the chat shows, saved to the user's Media (the
 *  same bytes already there answer that file, `duplicate`); 404 when the ref is not this chat's, 422 with why. */
export async function saveMediaRef(sessionId: string, ref: string): Promise<MediaRefSaved> {
  return apiRequest<MediaRefSaved>(`/api/sessions/${encodeURIComponent(sessionId)}/media-refs/save`, {
    method: "POST",
    body: { ref },
  });
}

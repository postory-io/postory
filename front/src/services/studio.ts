import { apiRequest } from "./api";
import type { StudioProjectKind, StudioProjectPage, StudioProjectSummary } from "@/types/studio";
import { deleteSession } from "./sessions";

interface BackendProjectSummary {
  id: string;
  /** "formatter" rows came from the Formatter, gone: never listed. */
  type: "ai" | "formatter";
  title: string;
  preview: string | null;
  accounts?: Array<{
    id: string;
    platform: string | null;
    username: string | null;
    display_name: string | null;
    avatar_url: string | null;
  }>;
  activity_state: "idle" | "processing";
  is_public?: boolean;
  created_at: string;
  updated_at: string;
}

interface BackendProjectPage {
  projects: BackendProjectSummary[];
  next_cursor: string | null;
  has_more: boolean;
}

/** A whitelist, like `transformSessionDetail` — an unmapped field is dropped silently. */
function transformSummary(project: BackendProjectSummary): StudioProjectSummary {
  return {
    id: project.id,
    kind: "ai",
    title: project.title,
    preview: project.preview,
    accounts: (project.accounts ?? []).map((account) => ({
      id: account.id,
      platform: account.platform,
      username: account.username,
      displayName: account.display_name,
      avatarUrl: account.avatar_url,
    })),
    activityState: project.activity_state,
    isPublic: project.is_public === true,
    createdAt: project.created_at,
    updatedAt: project.updated_at,
  };
}

export async function listStudioProjects({
  limit = 20,
  cursor,
  query,
}: {
  limit?: number;
  cursor?: string | null;
  query?: string;
} = {}): Promise<StudioProjectPage> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (cursor) params.set("cursor", cursor);
  if (query?.trim()) params.set("search", query.trim());
  const response = await apiRequest<BackendProjectPage>(`/api/studio/projects?${params}`);
  return {
    projects: response.projects.filter((project) => project.type === "ai").map(transformSummary),
    nextCursor: response.next_cursor,
    hasMore: response.has_more,
  };
}

export async function renameStudioProject(
  _kind: StudioProjectKind,
  id: string,
  title: string,
  signal?: AbortSignal,
): Promise<void> {
  await apiRequest(`/api/studio/ai-projects/${id}/title`, {
    method: "PATCH",
    body: { title },
    signal,
  });
}

export async function deleteStudioProject(
  _kind: StudioProjectKind,
  id: string,
  signal?: AbortSignal,
): Promise<void> {
  await deleteSession(id, signal);
}

import type { StudioProjectSummary } from "@/types/studio";

import { SESSION_BASE } from "./agentRoutes";

/** One date group of the chat panel's list ("Today", "Previous 7 days", a month). */
export type ProjectGroup = { label: string; projects: StudioProjectSummary[] };

/** Where a chat opens. */
export function projectHref(project: StudioProjectSummary) {
  return `${SESSION_BASE}/${project.id}`;
}

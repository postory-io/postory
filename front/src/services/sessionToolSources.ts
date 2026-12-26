import { ApiError, apiRequest } from "./api";
import type { components } from "@/types/api.generated";

/** What one tool call of a chat brought into its turn — a web search's results, a read link's page, a
 * connector's answer or write — as the agent read it, cut to its first 20 KB
 * (back/app/api/routes/sessions_tool_sources.py; the chat's owner only, else 404). */
export type ToolSource = components["schemas"]["ToolSourceResponse"];

/** `GET /api/sessions/{id}/tool-sources/{callId}`: `callId` is a tool chip's `sourceCallId`. */
export async function getToolSource(sessionId: string, callId: string): Promise<ToolSource> {
  return apiRequest<ToolSource>(
    `/api/sessions/${encodeURIComponent(sessionId)}/tool-sources/${encodeURIComponent(callId)}`,
    { method: "GET" },
  );
}

/** The card a connector of ours draws of one call's answer: its document and what it shows (`ConnectorWidget`). */
export type ToolWidget = components["schemas"]["ToolWidgetResponse"];

/** `GET …/tool-sources/{callId}/widget`, for a chip with `hasWidget`; null once the answer is no longer kept (30 days). */
export async function getToolWidget(sessionId: string, callId: string): Promise<ToolWidget | null> {
  try {
    return await apiRequest<ToolWidget>(
      `/api/sessions/${encodeURIComponent(sessionId)}/tool-sources/${encodeURIComponent(callId)}/widget`,
      { method: "GET" },
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

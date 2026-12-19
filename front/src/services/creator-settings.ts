import { apiRequest } from "./api";
import type { AgentPreferencesUpdate, CreatorSettingsResponse } from "@/types/creator-settings";

export async function getCreatorSettings(): Promise<CreatorSettingsResponse> {
  return apiRequest<CreatorSettingsResponse>("/api/creator-settings", {
    method: "GET",
  });
}

export async function updateCreatorSettings(
  agent_preferences: AgentPreferencesUpdate
): Promise<CreatorSettingsResponse> {
  return apiRequest<CreatorSettingsResponse>("/api/creator-settings", {
    method: "PUT",
    body: { agent_preferences },
  });
}

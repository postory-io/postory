export interface SectionPreferences {
  content: string;
  enabled: boolean;
}

/** The AI models the user chose, by kind; null: Postory's default. */
export interface AiModels {
  text: string | null;
  image: string | null;
  video: string | null;
}

export interface AgentPreferences {
  /** Absent on older servers. */
  ai_models?: AiModels;
  assistant_preferences: SectionPreferences;
  writer_preferences: SectionPreferences;
  /** Which local subscription providers are on, by provider key. */
  local_subscriptions?: Partial<Record<string, boolean>>;
}

export type AgentPreferencesUpdate = Partial<Omit<AgentPreferences, "local_subscriptions" | "ai_models">> & {
  ai_models?: Partial<AiModels>;
  local_subscriptions?: Partial<Record<string, boolean>>;
};

export interface CreatorSettingsResponse {
  agent_preferences: AgentPreferences;
}

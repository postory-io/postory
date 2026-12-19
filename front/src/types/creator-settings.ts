export interface SectionPreferences {
  content: string;
  enabled: boolean;
}

export interface AgentPreferences {
  assistant_preferences: SectionPreferences;
  writer_preferences: SectionPreferences;
  /** Which local subscription providers are on, by provider key. */
  local_subscriptions?: Partial<Record<string, boolean>>;
}

export type AgentPreferencesUpdate = Partial<Omit<AgentPreferences, "local_subscriptions">> & {
  local_subscriptions?: Partial<Record<string, boolean>>;
};

export interface CreatorSettingsResponse {
  agent_preferences: AgentPreferences;
}

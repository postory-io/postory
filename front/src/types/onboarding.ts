export interface OnboardingItem {
  key: string;
  done: boolean;
  skipped: boolean;
  label: string;
  description: string;
  action_type: "modal" | "navigate";
  action_target: string;
  /** One-word button label ("Connect", "Run", "Audit", "Post"). */
  cta: string;
  /**
   * Credit price of the step, when it costs credits — `null` for the free ones.
   * The chip is rendered from THIS, never from a number written into `label` or
   * `description`, so a repricing in `back/app/plans.py` moves the copy on its own.
   */
  cost: number | null;
  /** `true` when `cost` is a floor ("from N credits"), `false` when exact. */
  cost_from: boolean;
  /** Where the step sits: setup (connect) or a first value. */
  stage?: OnboardingStage | null;
}

export type OnboardingStage = "setup" | "value";

export interface OnboardingStatusResponse {
  completed: boolean;
  items: OnboardingItem[];
  completed_count: number;
  skipped_count: number;
  total: number;
  /** Key of the one next action, `null` when nothing is left. */
  next_key?: string | null;
  /** How `connect_ai` was done: an AI app over OAuth, or an API key that made a
   *  successful call; `null` while not done. */
  ai_connected_via?: AiConnectedVia | null;
  /** With "key": whether a key that made that call may publish and schedule. */
  ai_key_can_publish?: boolean | null;
}

export type AiConnectedVia = "app" | "key";

/** How the user's AI is linked, as /welcome's Connect your AI apps reads it. */
export interface AiLink {
  via: AiConnectedVia | null;
  /** With a key: may it publish and schedule; `null` when unknown or not a key. */
  canPublish: boolean | null;
}

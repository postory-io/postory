/**
 * TypeScript types for reference data from backend
 */

export interface ReferenceItem {
  id: number;
  name: string;
  slug: string;
  description: string | null;
  order: number;
}

export interface LanguageItem {
  id: number;
  name: string;
  slug: string;
  order: number;
}

export interface AIModelItem extends ReferenceItem {
  version: string | null;
  isDisabled: boolean;
  /** The key of the local subscription section this model belongs to (`ModelSection.key`);
   * absent on an API model, and everywhere while Postory runs without a subscription mode. */
  section?: string;
  /** Set on a section's model only: whether its section is ready, so it can be newly picked.
   * A chat or a stored pick that already holds it keeps it either way. */
  sectionReady?: boolean;
  /** Set on a section's model only: its name under the section's header ("Claude Sonnet 5.6"), which says the
   * subscription; `name` ("Claude Sonnet 5.6 (subscription)") is for every place no header names it. */
  menuName?: string;
}

/** A local subscription's state, as the AI bridge reads it. */
export type ModelSectionState = "ready" | "logged_out" | "limited" | "unavailable";

/**
 * A model menu section of a local subscription (Claude or Codex): listed only while
 * Postory runs locally with a subscription mode on, never in production.
 */
export interface ModelSection {
  key: string;
  /** "Claude subscription". */
  title: string;
  state: ModelSectionState;
  /** Why it is not ready ("Not logged in."); null when ready. */
  message: string | null;
  /** When a spent limit resets (ISO 8601 UTC), while limited. */
  resetsAt: string | null;
  /** How its models are reached: a subscription's CLI (`bridge`) or an Ollama server (`ollama`). */
  transport?: LocalAiTransport;
}

/** How a local provider's models are reached (`back/app/services/llm/local_ai_contracts.py`). */
export type LocalAiTransport = "bridge" | "ollama";

export interface ModeItem extends ReferenceItem {
  adminOnly: boolean;
}

export interface AllReferences {
  aiModels: AIModelItem[];
  modes: ModeItem[];
  postTypes: ReferenceItem[];
  socialMediaPlatforms: ReferenceItem[];
  translations: LanguageItem[];
  /** The model the chat composer opens on, read live by the backend: Sonnet while an
   * Anthropic key can serve it, else ChatGPT 6.2 Sol. */
  defaultModelSlug?: string | null;
  /** The local subscription sections, in menu order; absent when there are none. */
  modelSections?: ModelSection[];
}

/**
 * Dropdown option for session creation (single select)
 */
export interface DropdownOption {
  slug: string;
  name: string;
  description?: string;
}

/**
 * A chat model option. `picked` is set only when the user chose it in a picker
 * (the model dropdown, "Regenerate with"): the pre-selected default is the
 * system's choice, and once both Anthropic keys are spent only a picked Claude
 * model stays on Claude. It travels with the model into every
 * request and back from the session.
 */
export interface ModelOption extends DropdownOption {
  picked?: boolean;
}

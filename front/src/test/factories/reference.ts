/**
 * Reference-data factories (the dropdown catalogs from `/api/references`).
 *
 * The default deliberately includes one `adminOnly` mode and one `isDisabled`
 * AI model — those two flags are the only interesting branches in every picker
 * that reads this data, and a fixture without them tests nothing.
 */
import type {
  AIModelItem,
  AllReferences,
  LanguageItem,
  ModeItem,
  ModelSection,
  ModelSectionState,
  ReferenceItem,
} from "@/types/reference";

export function referenceItem(overrides: Partial<ReferenceItem> = {}): ReferenceItem {
  const slug = overrides.slug ?? "item";
  return { id: 1, name: slug, slug, description: null, order: 1, ...overrides };
}

export function modeItem(overrides: Partial<ModeItem> = {}): ModeItem {
  return { ...referenceItem(overrides), adminOnly: false, ...overrides };
}

export function aiModelItem(overrides: Partial<AIModelItem> = {}): AIModelItem {
  return { ...referenceItem(overrides), version: null, isDisabled: false, ...overrides };
}

export function languageItem(overrides: Partial<LanguageItem> = {}): LanguageItem {
  const slug = overrides.slug ?? "en";
  return { id: 1, name: "English", slug, order: 1, ...overrides };
}

/**
 * `/api/references` while Postory runs locally on a subscription (the back↔front
 * contract of): the API models, then the Claude and Codex rows with their
 * sections in the given states, then one row and section for each other provider named
 * (`grok: "ready"`). A row's `sectionReady` is what the service derives.
 */
export function makeSubscriptionReferenceData(
  states: { claude?: ModelSectionState; codex?: ModelSectionState } & Partial<Record<string, ModelSectionState>> = {},
  overrides: Partial<AllReferences> = {},
): AllReferences {
  const claude = states.claude ?? "ready";
  const codex = states.codex ?? "logged_out";
  const others = Object.entries(states).filter((e): e is [string, ModelSectionState] => e[0] !== "claude" && e[0] !== "codex" && !!e[1]);
  const named = (key: string) => `${key.charAt(0).toUpperCase()}${key.slice(1)}`;
  const base = makeReferenceData();
  const section = (key: string, title: string, state: ModelSectionState): ModelSection => ({
    key,
    title,
    state,
    message: state === "ready" ? null : state === "logged_out" ? "Not logged in." : state === "limited" ? "Usage limit reached." : "The AI bridge is not running.",
    resetsAt: state === "limited" ? "2026-12-03T10:00:00Z" : null,
  });
  return {
    ...base,
    aiModels: [
      ...base.aiModels,
      // Two rows a subscription, one per writer: named by their labels, `menuName` under the header.
      aiModelItem({ id: -1, slug: "claude-subscription", name: "Claude Opus 5.6 (subscription)", menuName: "Claude Opus 5.6", description: "Opus writes, Sonnet and Haiku assist", order: 100, section: "claude", sectionReady: claude === "ready" }),
      aiModelItem({ id: -2, slug: "claude-subscription-sonnet", name: "Claude Sonnet 5.6 (subscription)", menuName: "Claude Sonnet 5.6", description: "Sonnet writes, Sonnet and Haiku assist", order: 101, section: "claude", sectionReady: claude === "ready" }),
      aiModelItem({ id: -3, slug: "codex-subscription", name: "ChatGPT 6.2 Sol (subscription)", menuName: "ChatGPT 6.2 Sol", description: "GPT-6.2 Sol writes, Sol and Luna assist", order: 102, section: "codex", sectionReady: codex === "ready" }),
      aiModelItem({ id: -4, slug: "codex-subscription-astra", name: "ChatGPT 6.3 Astra (subscription)", menuName: "ChatGPT 6.3 Astra", description: "GPT-6.3 Astra writes, Sol and Luna assist", order: 103, section: "codex", sectionReady: codex === "ready" }),
      ...others.map(([key, state], i) => aiModelItem({ id: -5 - i, slug: `${key}-subscription`, name: `${named(key)} (subscription)`, menuName: named(key), order: 104 + i, section: key, sectionReady: state === "ready" })),
    ],
    modelSections: [
      section("claude", "Claude subscription", claude),
      section("codex", "Codex subscription", codex),
      ...others.map(([key, state]) => section(key, `${named(key)} subscription`, state)),
    ],
    defaultModelSlug: "claude-sonnet",
    ...overrides,
  };
}

export function makeReferenceData(overrides: Partial<AllReferences> = {}): AllReferences {
  return {
    modes: [
      modeItem({ id: 1, slug: "auto", name: "Auto", order: 1 }),
      // A second mode with no post-shaping dropdowns: the mode-change paths need one.
      modeItem({ id: 3, slug: "plain", name: "Plain", order: 3 }),
      // Admin-only: the only fixture carrying the `adminOnly` flag (services/references.ts
      // maps it), so it has to survive every mode the product retires.
      modeItem({ id: 4, slug: "internal-debug", name: "Internal debug", order: 4, adminOnly: true }),
    ],
    aiModels: [
      aiModelItem({ id: 1, slug: "gemini-flash", name: "Gemini Flash", order: 1 }),
      aiModelItem({ id: 2, slug: "claude-sonnet", name: "Claude Sonnet", order: 2 }),
      // Disabled: must render unselectable, not hidden.
      aiModelItem({ id: 3, slug: "legacy-model", name: "Legacy", order: 3, isDisabled: true }),
    ],
    postTypes: [
      // The chat's three post formats (back/app/services/post_formats.py); a description
      // on one, so a test sees the composer never sends it back.
      referenceItem({ id: 1, slug: "one_liner", name: "One-Liner", description: "One sentence", order: 1 }),
      referenceItem({ id: 2, slug: "thread", name: "Thread", order: 2 }),
      referenceItem({ id: 3, slug: "listicle", name: "Listicle", order: 3 }),
    ],
    socialMediaPlatforms: [
      // X / Threads / LinkedIn are co-equal main platforms; LinkedIn is paused.
      referenceItem({ id: 1, slug: "x", name: "X", order: 1 }),
      referenceItem({ id: 2, slug: "threads", name: "Threads", order: 2 }),
      referenceItem({ id: 3, slug: "linkedin", name: "LinkedIn", order: 3 }),
    ],
    translations: [
      languageItem({ id: 1, slug: "en", name: "English", order: 1 }),
      languageItem({ id: 2, slug: "uk", name: "Ukrainian", order: 2 }),
    ],
    ...overrides,
  };
}

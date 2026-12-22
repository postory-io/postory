/**
 * Reference data API service
 */
import { apiRequest } from "./api";
import type { AIModelItem, AllReferences, LocalAiTransport, ModelSection, ModelSectionState } from "@/types/reference";

interface BackendModelSection {
  key: string;
  title: string;
  state: ModelSectionState;
  message: string | null;
  resets_at: string | null;
  transport?: LocalAiTransport;
}

interface BackendReferences {
  ai_models: { id: number; name: string; slug: string; description: string | null; version: string | null; is_disabled: boolean; order: number; section?: string | null; menu_name?: string | null }[];
  modes: { id: number; name: string; slug: string; description: string | null; order: number; admin_only: boolean }[];
  post_types: { id: number; name: string; slug: string; description: string | null; order: number }[];
  social_media_platforms: { id: number; name: string; slug: string; description: string | null; order: number }[];
  translations: { id: number; name: string; slug: string; order: number }[];
  default_model_slug?: string | null;
  /** Only while Postory runs locally with a subscription mode on; absent or empty otherwise. */
  model_sections?: BackendModelSection[] | null;
}

// The retired Account Assistant's mode row (that product left Postory). The
// backend may still list it, and resolves it to the default mode; no picker offers it.
const RETIRED_MODE_SLUGS = new Set(["assistant"]);

function transformSection(s: BackendModelSection): ModelSection {
  return {
    key: s.key,
    title: s.title,
    state: s.state,
    message: s.message ?? null,
    resetsAt: s.resets_at ?? null,
    transport: s.transport ?? "bridge",
  };
}

/** A model row. A section's model gets its section and whether that is ready; an API
 * model keeps exactly the shape it had before sections existed. */
function transformModel(row: BackendReferences["ai_models"][number], ready: ReadonlySet<string>): AIModelItem {
  const { section, menu_name: menuName, ...m } = row;
  const item: AIModelItem = { ...m, isDisabled: m.is_disabled };
  if (section) {
    item.section = section;
    item.sectionReady = ready.has(section);
    // Its name under the section's header ("Claude Sonnet 5.6"); `name` says the subscription for every other place.
    item.menuName = menuName ?? m.name;
  }
  return item;
}

function transformReferences(data: BackendReferences): AllReferences {
  const sections = (data.model_sections ?? []).map(transformSection);
  const ready = new Set(sections.filter(s => s.state === "ready").map(s => s.key));
  return {
    aiModels: data.ai_models.map(m => transformModel(m, ready)),
    modes: data.modes
      .filter(m => !RETIRED_MODE_SLUGS.has(m.slug))
      .map(m => ({ ...m, adminOnly: m.admin_only })),
    postTypes: data.post_types,
    socialMediaPlatforms: data.social_media_platforms,
    translations: data.translations,
    defaultModelSlug: data.default_model_slug ?? null,
    ...(sections.length > 0 ? { modelSections: sections } : {}),
  };
}

/** Fetch all reference data from backend */
export async function fetchReferences(): Promise<AllReferences> {
  const response = await apiRequest<BackendReferences>("/api/references", {
    method: "GET",
  });
  return transformReferences(response);
}

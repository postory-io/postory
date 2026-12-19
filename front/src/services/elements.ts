/**
 * Elements API: a user's saved elements (`/api/elements`).
 */
import { apiRequest } from "./api";
import type { ElementCategory, ElementDraft, Element, ElementLink, ElementsList, UpdateElementRequest } from "@/types/elements";

interface BackendElementFile {
  asset_id: string;
  url: string | null;
  width: number | null;
  height: number | null;
  alt_text: string | null;
  available: boolean;
  media_type?: "image" | "video" | "audio" | null;
  duration_seconds?: number | null;
  file_name?: string | null;
}

interface BackendElement {
  id: string;
  name: string;
  slug: string;
  text: string;
  category: ElementCategory;
  images: BackendElementFile[];
  order: number;
  last_used_at: string | null;
  created_at: string;
  updated_at: string;
  // The links: not in the generated types until the contract is regenerated; an older server sends none.
  voice?: ElementLink | null;
  locations?: ElementLink[];
  props?: ElementLink[];
  characters?: ElementLink[];
}

const link = ({ id, slug, name }: ElementLink): ElementLink => ({ id, slug, name });

function transformItem(item: BackendElement): Element {
  return {
    id: item.id,
    name: item.name,
    slug: item.slug,
    text: item.text,
    category: item.category,
    images: item.images.map((image) => ({
      assetId: image.asset_id,
      url: image.url,
      width: image.width,
      height: image.height,
      altText: image.alt_text,
      available: image.available,
      mediaType: image.media_type ?? null,
      durationSeconds: image.duration_seconds ?? null,
      fileName: image.file_name ?? null,
    })),
    order: item.order,
    lastUsedAt: item.last_used_at,
    createdAt: item.created_at,
    updatedAt: item.updated_at,
    voice: item.voice ? link(item.voice) : null,
    locations: (item.locations ?? []).map(link),
    props: (item.props ?? []).map(link),
    characters: (item.characters ?? []).map(link),
  };
}

function itemBody(data: UpdateElementRequest): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (data.name !== undefined) body.name = data.name;
  if (data.slug !== undefined) body.slug = data.slug;
  if (data.text !== undefined) body.text = data.text;
  if (data.category !== undefined) body.category = data.category;
  if (data.assetIds !== undefined) body.asset_ids = data.assetIds;
  if (data.order !== undefined) body.order = data.order;
  if (data.voice !== undefined) body.voice = data.voice;
  if (data.locations !== undefined) body.locations = data.locations;
  if (data.props !== undefined) body.props = data.props;
  if (data.characters !== undefined) body.characters = data.characters;
  return body;
}

/** The user's items, in order. */
export async function listElements(): Promise<ElementsList> {
  const response = await apiRequest<{ items: BackendElement[]; limit: number }>("/api/elements", { method: "GET" });
  return { items: response.items.map(transformItem), limit: response.limit };
}

export async function createElement(data: ElementDraft): Promise<Element> {
  return transformItem(await apiRequest<BackendElement>("/api/elements", { method: "POST", body: itemBody(data) }));
}

/** The saved item, and how many of the user's skills a rename rewrote `@old` to `@new` in. */
export type UpdatedElement = Element & { skillsRewritten: number };

export async function updateElement(id: string, data: UpdateElementRequest): Promise<UpdatedElement> {
  // `skills_rewritten`: not in the generated types until the contract is regenerated; missing reads 0.
  const response = await apiRequest<BackendElement & { skills_rewritten?: number }>(`/api/elements/${id}`, { method: "PUT", body: itemBody(data) });
  return { ...transformItem(response), skillsRewritten: response.skills_rewritten ?? 0 };
}

export async function deleteElement(id: string): Promise<void> {
  await apiRequest<void>(`/api/elements/${id}`, { method: "DELETE" });
}

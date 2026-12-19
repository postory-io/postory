/**
 * Skills API: a user's saved instructions (`/api/skills`).
 */
import { apiRequest } from "./api";
import type { CreateSkillRequest, Skill, SkillKind, SkillsList, UpdateSkillRequest } from "@/types/skill";

interface BackendSkill {
  id: string;
  name: string;
  slug: string;
  description: string;
  instructions: string;
  kind: SkillKind;
  auto_apply?: boolean;
  always?: boolean;
  is_default: boolean;
  customized?: boolean;
  enabled: boolean;
  aspect?: string | null;
  cover_asset_id?: string | null;
  cover_url?: string | null;
  order: number;
  last_used_at: string | null;
  created_at: string;
  updated_at: string;
}

function transformSkill(s: BackendSkill): Skill {
  return {
    id: s.id,
    name: s.name,
    slug: s.slug,
    description: s.description,
    instructions: s.instructions,
    kind: s.kind,
    autoApply: s.auto_apply ?? true,
    always: s.always ?? false,
    isDefault: s.is_default ?? false,
    customized: s.customized ?? false,
    enabled: s.enabled ?? true,
    aspect: s.aspect ?? null,
    coverAssetId: s.cover_asset_id ?? null,
    coverUrl: s.cover_url ?? null,
    order: s.order ?? 0,
    lastUsedAt: s.last_used_at ?? null,
    createdAt: s.created_at,
    updatedAt: s.updated_at,
  };
}

function skillBody(data: UpdateSkillRequest): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (data.name !== undefined) body.name = data.name;
  if (data.slug !== undefined) body.slug = data.slug;
  if (data.description !== undefined) body.description = data.description;
  if (data.instructions !== undefined) body.instructions = data.instructions;
  if (data.kind !== undefined) body.kind = data.kind;
  if (data.autoApply !== undefined) body.auto_apply = data.autoApply;
  if (data.always !== undefined) body.always = data.always;
  if (data.enabled !== undefined) body.enabled = data.enabled;
  if (data.coverAssetId !== undefined) body.cover_asset_id = data.coverAssetId;
  if (data.order !== undefined) body.order = data.order;
  return body;
}

/** The user's skills in order (the defaults are added on the first read). */
export async function listSkills(): Promise<SkillsList> {
  const response = await apiRequest<{ skills: BackendSkill[]; limit: number }>("/api/skills", { method: "GET" });
  return { skills: response.skills.map(transformSkill), limit: response.limit };
}

export async function createSkill(data: CreateSkillRequest): Promise<Skill> {
  const response = await apiRequest<BackendSkill>("/api/skills", { method: "POST", body: skillBody(data) });
  return transformSkill(response);
}

export async function updateSkill(id: string, data: UpdateSkillRequest): Promise<Skill> {
  const response = await apiRequest<BackendSkill>(`/api/skills/${id}`, { method: "PUT", body: skillBody(data) });
  return transformSkill(response);
}

export async function deleteSkill(id: string): Promise<void> {
  await apiRequest<void>(`/api/skills/${id}`, { method: "DELETE" });
}

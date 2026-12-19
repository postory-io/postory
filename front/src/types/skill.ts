/** A skill's kind: `general` goes into text, images and videos, `image` into images only, `video` into videos only. */
export type SkillKind = "general" | "image" | "video";

/** A user's saved instruction: applied by its `/slug`, and while it is used automatically (`autoApply`)
 * picked by the agent from its description when a request fits, or attached to every post, image or video of its kind
 * (`always`). */
export interface Skill {
  id: string;
  name: string;
  /** Kebab-case, unique per user: what `/slug` in the composer calls. */
  slug: string;
  /** When to use it: the agent reads it to choose the skill; empty, the start of its instructions stands in. */
  description: string;
  instructions: string;
  kind: SkillKind;
  /** Use automatically: Postory picks it by its description (or attaches it, `always`); off, only its `/slug` runs it. */
  autoApply: boolean;
  /** Applied to every post (general), image or video of its kind instead of chosen by its description. */
  always: boolean;
  /** A seeded default (Fix & Format first): turned off, never deleted; its slug is fixed. */
  isDefault: boolean;
  /** A default the user edited: it keeps their text and no longer follows Postory's updates. */
  customized?: boolean;
  /** Off: applied nowhere and left out of the `/` menu; still listed in Settings. */
  enabled: boolean;
  /** The shape an image skill draws in when none is picked (a default's: Create character "16:9"); null: none. */
  aspect?: string | null;
  /** Its own cover picture's address; null or absent: a default's art, or one drawn from its name. */
  coverUrl?: string | null;
  /** The library file that is its own cover; null or absent: none (or its file was deleted). */
  coverAssetId?: string | null;
  order: number;
  lastUsedAt: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface SkillsList {
  skills: Skill[];
  /** How many skills one user may keep. */
  limit: number;
}

export interface CreateSkillRequest {
  name: string;
  /** Left out: derived from the name on the server. */
  slug?: string;
  description: string;
  instructions: string;
  kind: SkillKind;
  autoApply: boolean;
  always?: boolean;
  /** Left out: on. */
  enabled?: boolean;
  /** A library image for its cover; "" takes the cover off; left out: as it is (a new skill: none). */
  coverAssetId?: string;
}

export type UpdateSkillRequest = Partial<CreateSkillRequest> & { order?: number };

/** A skill a reply applied (`ChatMessage.skillsUsed`): the user's chip, or one the agent picked (`auto`). */
export interface SkillUsedRef {
  id: string;
  slug: string;
  name: string;
  auto: boolean;
}

/** The API's caps (back/app/schemas/skill.py). */
export const SKILL_NAME_MAX = 80;
export const SKILL_SLUG_MAX = 64;
export const SKILL_DESCRIPTION_MAX = 300;
export const SKILL_INSTRUCTIONS_MAX = 8000;
/** The most skills one message carries (SendMessageRequest.skill_ids). */
export const MAX_SKILLS_PER_MESSAGE = 5;

/**
 * The text side of skills: the `/query` the caret is in (the composer's `/` menu),
 * replacing it with the picked `/slug` (or taking it out: a refused pick), the skills
 * a query finds, the `/slug`s a message names and their runs to colour, and a slug
 * derived from a name as the server derives it.
 */
import { atTokens } from "@/components/chat/atTokens"
import { MAX_SKILLS_PER_MESSAGE, SKILL_SLUG_MAX, type Skill } from "@/types/skill"

import { addToken, cutTokens, replaceQuery, type TextQuery } from "./textMenuQuery"

export type SlashQuery = TextQuery

/** `/` at a line's start or after whitespace, then anything but whitespace or another `/`
 *  (a URL's `//` or a path never opens it). */
const SLASH_BEFORE_CARET = /(^|\s)\/([^\s/]{0,64})$/u

/** The `/query` ending at `caret`, or null when the caret is not in one. */
export function slashQueryAt(value: string, caret: number): SlashQuery | null {
  const match = SLASH_BEFORE_CARET.exec(value.slice(0, caret))
  if (!match) return null
  const query = match[2]
  return { start: caret - query.length - 1, end: caret, query }
}

/** `value` with the `/query` taken out (a pick refused for want of room) and the caret where it was. */
export function removeSlashQuery(value: string, at: SlashQuery): { value: string; caret: number } {
  const before = value.slice(0, at.start)
  let after = value.slice(at.end)
  // One space is enough: "write /hoo about" → "write about", "/hoo write" → "write".
  if (/^ /.test(after) && (before === "" || /\s$/.test(before))) after = after.slice(1)
  return { value: before + after, caret: before.length }
}

function lower(text: string): string {
  return text.toLocaleLowerCase()
}

/** Whether Postory applies the skill with nobody naming it. In the chat: every one used automatically. In the
 *  Generate image and video windows only the `always` ones, never the post writers' Writing style. */
export function appliesItself(skill: Skill, inChat: boolean): boolean {
  if (!skill.enabled || !skill.autoApply) return false
  return inChat || (skill.always && !(skill.isDefault && skill.slug === "writing-style"))
}

/** Last used first, then the user's order. */
export function bySkillUse(a: Skill, b: Skill): number {
  const used = (b.lastUsedAt ?? "").localeCompare(a.lastUsedAt ?? "")
  return used !== 0 ? used : a.order - b.order
}

/** The skills a `/query` finds: by slug or name (case ignored, Cyrillic too), slug starts first. */
export function matchSkills(skills: Skill[], query: string): Skill[] {
  const q = lower(query.trim())
  const sorted = [...skills].sort(bySkillUse)
  if (!q) return sorted
  const starts = (s: Skill) => s.slug.startsWith(q) || lower(s.name).startsWith(q)
  const found = sorted.filter((s) => s.slug.includes(q) || lower(s.name).includes(q))
  return [...found.filter(starts), ...found.filter((s) => !starts(s))]
}

/** The popup's search: the skills whose name or description holds the words (case ignored), in their order; blank finds all. */
export function searchSkills(skills: Skill[], query: string): Skill[] {
  const words = lower(query).split(/\s+/).filter(Boolean)
  if (!words.length) return skills
  return skills.filter((s) => {
    const text = lower(`${s.name} ${s.description}`)
    return words.every((word) => text.includes(word))
  })
}

/** A typed `/slug` with nothing glued to it: at a line's start or after whitespace, before whitespace or the end. */
// No lookbehind: Safari < 16.4 cannot parse one (scripts/check-no-lookbehind.mjs); the lead is group 1.
const TYPED_SLUG = /(^|\s)\/([a-z0-9]+(?:-[a-z0-9]+)*)(?=\s|$)/giu

/** Each typed `/slug` in `text`: where its `/` is and its slug as typed. */
function slugTokens(text: string): Array<{ start: number; slug: string }> {
  return [...text.matchAll(TYPED_SLUG)].map((m) => ({ start: m.index + m[1].length, slug: m[2] }))
}

/**
 * The user's skills a message names by an exact `/slug` (case ignored), in its order,
 * each once — the message keeps the text (the server cuts it before a model reads it:
 * `back/app/services/sessions/turn_skills.cut_skill_slugs`); past `max` a `/slug` is text alone.
 */
export function typedSkills(
  message: string,
  skills: Skill[],
  { max = MAX_SKILLS_PER_MESSAGE }: { max?: number } = {},
): Skill[] {
  const bySlug = new Map(skills.map((s) => [s.slug, s]))
  const picked: Skill[] = []
  for (const { slug } of slugTokens(message)) {
    const skill = bySlug.get(slug.toLowerCase())
    if (!skill || picked.includes(skill) || picked.length >= max) continue
    picked.push(skill)
  }
  return picked
}

/** Every `/slug` typed in `text`, lowercase (known skills or not). */
export function typedSlugs(text: string): Set<string> {
  return new Set(slugTokens(text).map((t) => t.slug.toLowerCase()))
}

/** `text` with a `/slug ` at its start for each skill it does not name yet, in their order. */
export function withSkillSlugs(text: string, slugs: string[]): string {
  const typed = typedSlugs(text)
  const missing = slugs.filter((slug) => !typed.has(slug.toLowerCase()))
  if (!missing.length) return text
  return `${missing.map((slug) => `/${slug}`).join(" ")} ${text.replace(/^[ \t]+/, "")}`
}

/** `text` as plain runs, the `/slug`s of `slugs` and the `@slug`s of `elementSlugs` or `connectorSlugs` (all lowercase,
 *  one `@` namespace), to draw each in colour. */
export function skillTextParts(
  text: string, slugs: ReadonlySet<string>, elementSlugs?: ReadonlySet<string> | null,
  connectorSlugs?: ReadonlySet<string> | null,
): Array<{ text: string; skill: boolean }> {
  const tokens = slugTokens(text).filter((t) => slugs.has(t.slug.toLowerCase()))
  if (elementSlugs?.size || connectorSlugs?.size) {
    tokens.push(...atTokens(text).filter((t) => elementSlugs?.has(t.slug) || connectorSlugs?.has(t.slug)))
  }
  tokens.sort((a, b) => a.start - b.start)
  const parts: Array<{ text: string; skill: boolean }> = []
  let at = 0
  for (const { start, slug } of tokens) {
    if (start > at) parts.push({ text: text.slice(at, start), skill: false })
    parts.push({ text: text.slice(start, start + 1 + slug.length), skill: true })
    at = start + 1 + slug.length
  }
  if (at < text.length) parts.push({ text: text.slice(at), skill: false })
  return parts
}

/** How many characters of `text` are the user's own words: its known `/slug`s and `@slug`s, each with
 *  one blank beside it, are not counted. */
export function ownTextLength(
  text: string, slugs: ReadonlySet<string> = new Set(), elementSlugs?: ReadonlySet<string> | null,
): number {
  let own = ""
  let afterToken = false
  for (const part of skillTextParts(text, slugs, elementSlugs)) {
    if (part.skill) {
      afterToken = true
      continue
    }
    // "write /hook now" is "write now": of the blanks on a token's two sides one stays.
    const drop = afterToken && /^\s/.test(part.text) && (own === "" || /\s$/.test(own))
    own += drop ? part.text.slice(1) : part.text
    afterToken = false
  }
  return (afterToken ? own.replace(/\s$/, "") : own).length
}

/** `value` with `/slug ` added at its end, after one space (the panel's toggle on). */
export function addSkillSlug(value: string, slug: string): string {
  return addToken(value, `/${slug}`)
}

/** `value` with every typed `/slug` of this skill taken out, with one separator beside it (the toggle off). */
export function removeSkillSlug(value: string, slug: string): string {
  return cutTokens(value, slugTokens(value).filter((t) => t.slug.toLowerCase() === slug).map((t) => t.start), slug)
}

/** The `/query` the menu was opened on, replaced by the picked skill's `/slug ` (the caret after it). */
export function replaceSlashQuery(value: string, at: SlashQuery, slug: string): { value: string; caret: number } {
  return replaceQuery(value, at, `/${slug}`)
}

// Cyrillic to Latin, as the server derives a slug (back/app/services/skills.py _CYRILLIC).
const CYRILLIC_FROM = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюяёыэъ"
const CYRILLIC_TO = "a b v h g d e ye zh z y i yi y k l m n o p r s t u f kh ts ch sh shch _ yu ya yo y e _".split(" ")

/** A kebab-case slug from a name ("Hook first!" → "hook-first", "…" → "pryvit-svit"); "" when nothing Latin is left. */
export function slugifySkillName(name: string): string {
  let latin = ""
  for (const ch of lower(name)) {
    const index = CYRILLIC_FROM.indexOf(ch)
    if (index >= 0) latin += CYRILLIC_TO[index] === "_" ? "" : CYRILLIC_TO[index]
    else if (!"'’ʼ`".includes(ch)) latin += ch
  }
  const ascii = latin.normalize("NFKD").replace(/[̀-ͯ]/g, "")
  return cleanSlug(ascii)
}

/** A slug as typed: lowercase, anything else a single hyphen, none at the ends. */
export function cleanSlug(text: string, { trim = true }: { trim?: boolean } = {}): string {
  const slug = lower(text).replace(/^\/+/, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+/, "")
  const capped = slug.slice(0, SKILL_SLUG_MAX)
  return trim ? capped.replace(/-+$/, "") : capped
}

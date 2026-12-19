/**
 * `@slug` in a text: an element named in it. The rule is
 * `components/chat/atTokens.ts`, the server's too; only a slug of the user's own items is
 * an element (a connector's is the connector's, `@50` and `$TSLA` are text).
 */
import { atQueryAt, atTokens } from "@/components/chat/atTokens"
import type { TextQuery } from "@/components/skills/textMenuQuery"
import { addToken, cutTokens } from "@/components/skills/textMenuQuery"
import type { Element } from "@/types/elements"

/** Each `@slug` in `text`, an item's or not: where its `@` is and its slug, lowercase. */
export const elementTokens = atTokens

/** Whether `text` names `slug` by `@slug`. */
export function namesElement(text: string | null | undefined, slug: string): boolean {
  return !!text && elementTokens(text).some((token) => token.slug === slug)
}

/** The names of the skills whose instructions name `slug`: its rename or delete leaves plain text there. */
export function elementItemUses(slug: string, skills: ReadonlyArray<{ name: string; instructions: string }>): string[] {
  return skills.filter((skill) => namesElement(skill.instructions, slug)).map((skill) => skill.name)
}

/** The user's items `text` names, in its order, each once. */
export function typedElements(text: string, items: Element[]): Element[] {
  const bySlug = new Map(items.map((item) => [item.slug, item]))
  const slugs = new Set(elementTokens(text).map((token) => token.slug))
  return [...slugs].flatMap((slug) => bySlug.get(slug) ?? [])
}

/** `value` with `@slug ` added at its end (a panel tile on). */
export function addElementSlug(value: string, slug: string): string {
  return addToken(value, `@${slug}`)
}

/** `value` with every `@slug` of this item taken out (the tile off). */
export function removeElementSlug(value: string, slug: string): string {
  return cutTokens(value, elementTokens(value).filter((token) => token.slug === slug).map((token) => token.start), slug)
}

/** The `@query` ending at `caret` for an elements-only menu, or null: `@` alone lists them all, `@5` is none. */
export function elementQueryAt(value: string, caret: number): TextQuery | null {
  return atQueryAt(value, caret)
}

/** The items an `@query` finds: their slug starts with it (first), or a word of their name does (case ignored, any alphabet); last used first. */
export function matchElements(items: Element[], query: string): Element[] {
  const q = query.toLocaleLowerCase()
  const sorted = [...items].sort((a, b) => (b.lastUsedAt ?? "").localeCompare(a.lastUsedAt ?? "") || a.order - b.order)
  const bySlug = sorted.filter((item) => item.slug.startsWith(q))
  const byName = sorted.filter((item) =>
    !item.slug.startsWith(q) && item.name.toLocaleLowerCase().split(/[^\p{L}\p{M}\p{N}]+/u).some((word) => word.startsWith(q)))
  return [...bySlug, ...byName]
}

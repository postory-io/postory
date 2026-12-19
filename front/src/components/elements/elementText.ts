/**
 * The text side of the elements: a command as typed or derived from a name, an item
 * whose whole text is one color, and the page's search.
 */
import { cleanSlug, slugifySkillName } from "@/components/skills/skillText"
import type { Element } from "@/types/elements"

export const ELEMENTS_SETTINGS_PATH = "/settings/elements"

/** An `@command` from a name, as the server derives it (back/app/services/elements.py `derived_slug`):
 *  "Brand name" → "brand-name", "3D logo" → "element-3d-logo"; "" when nothing Latin is left. */
export function slugifyElementName(name: string): string {
  const slug = slugifySkillName(name)
  return /^[0-9]/.test(slug) ? cleanSlug(`element-${slug}`) : slug
}

/** An `@command` as typed: lowercase, anything else a single hyphen, from its first letter (`@50` names nothing). */
export function cleanElementSlug(text: string, options?: { trim?: boolean }): string {
  return cleanSlug(text, options).replace(/^[^a-z]+/, "")
}

const HEX_COLOR = /^#(?:[0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$/i

/** The color when the whole text is one hex color (`#C8553D`), else null. */
export function hexColor(text: string): string | null {
  const value = text.trim()
  return HEX_COLOR.test(value) ? value : null
}

/** The items whose name, command or text holds every word (case ignored), in their order; blank finds all. */
export function searchElements(items: Element[], query: string): Element[] {
  const words = query.toLocaleLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return items
  return items.filter((item) => {
    const text = `${item.name} @${item.slug} ${item.text}`.toLocaleLowerCase()
    return words.every((word) => text.includes(word))
  })
}

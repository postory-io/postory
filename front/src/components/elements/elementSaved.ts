import analytics from "@/lib/analytics"
import type { IntlShape } from "react-intl"
import { toast } from "sonner"

import type { UpdatedElement } from "@/services/elements"
import type { Element } from "@/types/elements"

/** Where the app made an element (the server counts agent, mcp and api itself, plan decision 9). */
export type ElementSource = "settings" | "chat_media" | "library"

/** A new element: counted in product analytics by its category and where it was made. */
export function trackElementCreated(item: Element, source: ElementSource): void {
  analytics.capture("element_created", { category: item.category, source })
}

/** An edit saved: "Item saved", or, after a rename the server carried into the user's skills, where it did. */
export function toastElementSaved(intl: IntlShape, before: Element, saved: UpdatedElement): void {
  if (saved.slug !== before.slug && saved.skillsRewritten > 0) {
    toast.success(intl.formatMessage(
      { id: "elements.toast.renamed_in_skills", defaultMessage: "Updated @{old} to @{slug} in {count, plural, one {# skill} other {# skills}}" },
      { old: before.slug, slug: saved.slug, count: saved.skillsRewritten },
    ))
    return
  }
  toast.success(intl.formatMessage({ id: "elements.toast.updated", defaultMessage: "Element saved" }))
}

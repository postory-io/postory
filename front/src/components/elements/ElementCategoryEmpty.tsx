"use client"

import { Plus, type LucideIcon } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import type { ElementCategory } from "@/types/elements"

import { CATEGORY_ICON } from "./elementCategories"

/** What an empty category tab says: what this kind of element is, for a user who meets it the first time. */
function emptyCopy(intl: IntlShape, category: ElementCategory): { title: string; description: string; add: string } {
  switch (category) {
    case "character":
      return {
        title: intl.formatMessage({ id: "elements.empty.character_title", defaultMessage: "No characters yet" }),
        description: intl.formatMessage({ id: "elements.empty.character", defaultMessage: "Your hero for images and videos: a person, a mascot or an animal. Save a few photos once, and every scene keeps them looking the same." }),
        add: intl.formatMessage({ id: "elements.empty.character_add", defaultMessage: "Add a character" }),
      }
    case "prop":
      return {
        title: intl.formatMessage({ id: "elements.empty.prop_title", defaultMessage: "No props yet" }),
        description: intl.formatMessage({ id: "elements.empty.prop", defaultMessage: "Your product or any object: a bottle, a box, a gadget, a mug. Images and videos show it with its exact shape, label and colors." }),
        add: intl.formatMessage({ id: "elements.empty.prop_add", defaultMessage: "Add a prop" }),
      }
    case "location":
      return {
        title: intl.formatMessage({ id: "elements.empty.location_title", defaultMessage: "No locations yet" }),
        description: intl.formatMessage({ id: "elements.empty.location", defaultMessage: "A place your scenes happen in: your studio, a shop, an office, a street at night. Save its photos and set any image or video there." }),
        add: intl.formatMessage({ id: "elements.empty.location_add", defaultMessage: "Add a location" }),
      }
    case "brand":
      return {
        title: intl.formatMessage({ id: "elements.empty.brand_title", defaultMessage: "No brand elements yet" }),
        description: intl.formatMessage({ id: "elements.empty.brand", defaultMessage: "Anything that makes your company’s style: a logo, colors, fonts, backgrounds for your screenshots, a tagline, a tone of voice, a brand board. Images, videos and posts follow it." }),
        add: intl.formatMessage({ id: "elements.empty.brand_add", defaultMessage: "Add a brand element" }),
      }
    case "voice":
      return {
        title: intl.formatMessage({ id: "elements.empty.voice_title", defaultMessage: "No voices yet" }),
        description: intl.formatMessage({ id: "elements.empty.voice", defaultMessage: "A voice your videos speak in: one clean sample of 2–15 seconds, such as an ElevenLabs or MiniMax voice-over. Upload one, or save it from a chat." }),
        add: intl.formatMessage({ id: "elements.empty.voice_add", defaultMessage: "Add a voice" }),
      }
    default:
      return {
        title: intl.formatMessage({ id: "elements.empty.other_title", defaultMessage: "Nothing in Other yet" }),
        description: intl.formatMessage({ id: "elements.empty.other", defaultMessage: "Anything else you reuse: a call to action, hashtags, a signature, a product description, a reference photo or video." }),
        add: intl.formatMessage({ id: "elements.empty.other_add", defaultMessage: "Add an element" }),
      }
  }
}

/** A category tab with nothing in it (both galleries): what this kind is, and a button that starts one. */
export function ElementCategoryEmpty({ category, onNew, disabled, "data-testid": testId }: {
  category: ElementCategory
  onNew: () => void
  disabled?: boolean
  "data-testid"?: string
}) {
  const intl = useIntl()
  const copy = emptyCopy(intl, category)
  return (
    <EmptyState
      icon={CATEGORY_ICON[category] as LucideIcon}
      size="compact"
      title={copy.title}
      description={copy.description}
      action={(
        <Button type="button" variant="outline" onClick={onNew} disabled={disabled} data-testid="element-category-new">
          <Plus className="size-4" aria-hidden />
          {copy.add}
        </Button>
      )}
      data-testid={testId}
    />
  )
}

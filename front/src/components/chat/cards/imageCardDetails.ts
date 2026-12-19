import type { IntlShape } from "react-intl"

import type { AiImageModels } from "@/services/aiImages"
import type { ActionCard, ImageCardReference } from "@/types/session"

/** What a generated chat image was made from: its card's chip and its viewer's details column. */
export interface ImageCardDetails {
  /** The exact text sent to the image model beyond Postory's fixed template; an older card: its prompt. */
  prompt: string | null
  /** The user's own prompt, sent as written. */
  verbatim: boolean
  /** The model's display name; null while the models load. */
  modelLabel: string | null
  aspect: string | null
  /** The tier drawn; an older card: its model's default. */
  resolution: string | null
  references: ImageCardReference[]
  /** What it cost ("No credits charged", "Grok subscription, 0 credits"); null before it is drawn. */
  charged?: string | null
}

/** The card's details with the model's name from the models list (an unlisted model: its id's last part). */
export function imageCardDetails(card: ActionCard, models: AiImageModels | null): ImageCardDetails {
  const model = card.model ? models?.models.find((m) => m.id === card.model) ?? null : null
  const modelLabel = model?.label ?? (card.model && models ? card.model.split("/").pop() ?? card.model : null)
  return {
    prompt: card.sentPrompt ?? card.prompt ?? null,
    verbatim: card.verbatim === true,
    modelLabel,
    aspect: card.aspect ?? null,
    resolution: card.resolution ?? model?.default_resolution ?? null,
    references: card.references ?? [],
  }
}

/** "Photo 2" / "Photo 2 or Photo 3" / "the post's image": the photos an image starts from. */
export function imageReferenceNames(references: ImageCardReference[], intl: IntlShape, type: "conjunction" | "disjunction" = "disjunction"): string | null {
  const names = references.map((ref) => ref.kind === "chat_photo" && ref.n
    ? intl.formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: ref.n })
    : intl.formatMessage({ id: "chat.image.post_image", defaultMessage: "the post's image" }))
  return names.length ? intl.formatList([...new Set(names)], { type }) : null
}

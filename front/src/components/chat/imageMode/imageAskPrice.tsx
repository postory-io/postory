import { useIntl, type IntlShape } from "react-intl"

import { aiImagePriceText } from "@/components/media/aiImageText"
import { namesCredits } from "@/components/media/aiPriceText"
import { aiImagePrice } from "@/components/media/useAiImageForm"
import type { AiImageModel } from "@/services/aiImages"

/** The price of the image a card's fill asks for, before it is sent: "Image · {model} · up to N credits". */
export function ImageAskPrice({ model, hasPhotos, resolution }: { model: AiImageModel; hasPhotos: boolean; resolution: string | null | undefined }) {
  const intl = useIntl()
  const price = aiImagePrice(model, hasPhotos, resolution)
  if (!namesCredits(price)) return null
  return (
    <p data-testid="image-ask-chip" className="px-3 pt-2 text-xs text-dim">
      {intl.formatMessage(
        { id: "chat.image.ask_price", defaultMessage: "Image · {model} · {price}" },
        { model: model.label, price: aiImagePriceText(price, intl) },
      )}
    </p>
  )
}

/** A held image turn's line with the price it is redrawn at; null while no price is final (no model, or its
 * elements not read yet). Edited, the words go as a message, still drawn with this model and tier. */
export function heldImagePriceLine(
  { edited, model, withPhotos, checking, resolution }: { edited: boolean; model: AiImageModel | null; withPhotos: boolean; checking: boolean; resolution: string | null | undefined },
  intl: IntlShape,
): string | null {
  const price = model && (withPhotos || !checking) ? aiImagePrice(model, withPhotos, resolution) : null
  if (price === null || !model || !namesCredits(price)) return null
  return edited
    ? intl.formatMessage(
      { id: "chat.image.held_edited_price", defaultMessage: "Image · {model} · {price} · edited, the agent reads your words" },
      { model: model.label, price: aiImagePriceText(price, intl) },
    )
    : intl.formatMessage(
      { id: "chat.image.held_price", defaultMessage: "Image · {model} · {price} · send as is to redraw" },
      { model: model.label, price: aiImagePriceText(price, intl) },
    )
}

import type { IntlShape } from "react-intl"

import { aiImagePriceText } from "@/components/media/aiImageText"
import { namesCredits } from "@/components/media/aiPriceText"
import { aiImagePrice } from "@/components/media/useAiImageForm"
import { aiVideoFromPrice, type AiVideoChoice } from "@/components/media/useAiVideoForm"
import type { AiImageModel } from "@/services/aiImages"
import type { AiVideoModel } from "@/services/aiVideos"

/** A video model's row: what this video would cost with it at the picked settings (`at`: them as it makes them;
 * `price`: all it would take of the form counted, null when that can't be priced), its least only before a pick; a subscription's (0) reads "Free", as the image rows. */
export function videoModelPriceMeta(m: AiVideoModel, at: AiVideoChoice | null, choice: AiVideoChoice | null, price: number | null, intl: IntlShape): { meta?: string } {
  const { formatMessage } = intl
  const from = at ? null : aiVideoFromPrice(m)
  if (!namesCredits(price ?? from)) return {}
  return price === 0 || (price === null && from === 0)
    ? { meta: formatMessage({ id: "ai_video.model_price_free", defaultMessage: "Free" }) }
    : price !== null
    ? { meta: at && choice && at.duration !== choice.duration
        ? formatMessage({ id: "ai_video.model_price_at", defaultMessage: "{seconds} s · {credits, plural, one {# credit} other {# credits}}" }, { seconds: at.duration, credits: price })
        : formatMessage({ id: "ai_video.model_price", defaultMessage: "{credits, plural, one {# credit} other {# credits}}" }, { credits: price }) }
    : from !== null
    ? { meta: formatMessage({ id: "ai_video.model_from", defaultMessage: "from {credits, plural, one {# credit} other {# credits}}" }, { credits: from }) }
    : {}
}

/** An image model's row: what an image costs with it — with the photos or without when known, else its range. */
export function imageModelPriceMeta(m: AiImageModel, withPhotos: boolean | undefined, resolution: string | null | undefined, intl: IntlShape): string | undefined {
  const { formatMessage } = intl
  const plain = aiImagePrice(m, false, resolution)
  const photos = aiImagePrice(m, true, resolution)
  if (!namesCredits(withPhotos === undefined ? Math.max(plain, photos) : withPhotos ? photos : plain)) return undefined
  return withPhotos !== undefined
    ? aiImagePriceText(withPhotos ? photos : plain, intl)
    : photos > plain
    ? formatMessage(
        { id: "ai_image.model_price_range", defaultMessage: "{plain}–{photos} credits" },
        { plain, photos },
      )
    : plain === 0
      ? formatMessage({ id: "ai_image.model_price_free", defaultMessage: "Free" })
      : formatMessage(
          { id: "ai_image.model_price_flat", defaultMessage: "{plain, plural, one {# credit} other {# credits}}" },
          { plain },
        )
}

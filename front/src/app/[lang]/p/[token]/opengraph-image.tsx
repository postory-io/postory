import { linkCard, noCard, postCard } from "@/lib/linkCard"
import { SHARE_CARD_SIZE } from "@/lib/shareCard"
import { loadPreview } from "./loadPreview"

export const alt = "The post"
export const size = { ...SHARE_CARD_SIZE }
export const contentType = "image/png"

/** The link's picture in a messenger: the post itself. A link that is off has none. */
export default async function Image({ params }: { params: Promise<{ token: string }> }) {
  const preview = await loadPreview((await params).token)
  if (!preview) return noCard()
  return linkCard({ ...postCard(preview.accounts), fallback: "Post preview", note: "Shared from Postory" })
}

import { serverIntl } from "@/lib/i18n/serverIntl"
import { linkCard, noCard } from "@/lib/linkCard"
import { SHARE_CARD_SIZE } from "@/lib/shareCard"
import { loadChat } from "./loadChat"
import { sharedChatTitle } from "./sharedChatText"

export const alt = "A chat with Postory Agent"
export const size = { ...SHARE_CARD_SIZE }
export const contentType = "image/png"

/** The chat link's picture in a messenger: the chat's name and the first picture made in it. */
export default async function Image({ params }: { params: Promise<{ token: string }> }) {
  const chat = await loadChat((await params).token)
  if (!chat) return noCard()
  const media = chat.messages.flatMap((m) => m.media ?? [])
  const shown = (made: boolean) => media.filter((m) => !!m.made === made).map((m) => (m.kind === "image" ? m.url : m.poster_url)).find(Boolean)
  return linkCard({ text: sharedChatTitle(chat, await serverIntl()), fallback: "Chat with Postory Agent", note: "A chat with Postory Agent", image: shown(true) ?? shown(false) })
}

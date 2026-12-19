import type { Metadata } from "next"
import { notFound } from "next/navigation"
import { serverIntl } from "@/lib/i18n/serverIntl"
import { SITE_URL } from "@/edition/site"
import { sharePreview } from "@/lib/shareCard"
import { SharedChatView } from "./SharedChatView"
import { loadChat } from "./loadChat"
import { sharedChatSummary, sharedChatTitle } from "./sharedChatText"

export const dynamic = "force-dynamic"
export const revalidate = 0
export const fetchCache = "force-no-store"

type Props = { params: Promise<{ token: string }> }

/** The link's preview in a messenger: the chat's name and what is in it. Never indexed (next.config.ts twin). */
export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { token } = await params
  const [chat, intl] = await Promise.all([loadChat(token), serverIntl()])
  const robots = { index: false, follow: false }
  if (!chat) {
    return { title: intl.formatMessage({ id: "shared_chat.not_available", defaultMessage: "Chat not available" }), robots }
  }
  const title = sharedChatTitle(chat, intl)
  const description = sharedChatSummary(chat, intl)
  return {
    title,
    description,
    robots,
    ...sharePreview({
      title,
      description,
      url: `${SITE_URL}/share/${token}`,
      image: null,
    }),
  }
}

export default async function SharedChatPage({ params }: Props) {
  const { token } = await params
  const chat = await loadChat(token)
  if (!chat) notFound()
  return <SharedChatView chat={chat} />
}

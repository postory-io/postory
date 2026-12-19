import type { IntlShape } from "react-intl"

import type { SharedChat } from "@/services/chatShareLinks"

const TITLE_CHARS = 80

/** The chat's name; one with none yet: the first line its owner wrote. */
export function sharedChatTitle(chat: SharedChat, intl: Pick<IntlShape, "formatMessage">): string {
  const first = chat.messages.find((m) => m.role === "user" && m.content?.trim())?.content ?? ""
  const title = chat.title?.trim() || first.trim().split("\n")[0]
  if (!title) return intl.formatMessage({ id: "shared_chat.untitled", defaultMessage: "Chat with Postory Agent" })
  return title.length > TITLE_CHARS ? `${title.slice(0, TITLE_CHARS - 1).trimEnd()}…` : title
}

/** "A chat with Postory Agent: 3 posts, 5 images, 1 video". */
export function sharedChatSummary(chat: SharedChat, intl: Pick<IntlShape, "formatMessage" | "formatList">): string {
  const media = chat.messages.flatMap((m) => [...(m.media ?? []), ...(m.files ?? [])])
  const of = (kind: string) => media.filter((m) => m.kind === kind && m.url).length
  const [posts, images, videos, audio] = [chat.posts.length, of("image"), of("video"), of("audio")]
  const parts = [
    posts > 0 && intl.formatMessage({ id: "shared_chat.count_posts", defaultMessage: "{count, plural, one {# post} other {# posts}}" }, { count: posts }),
    images > 0 && intl.formatMessage({ id: "shared_chat.count_images", defaultMessage: "{count, plural, one {# image} other {# images}}" }, { count: images }),
    videos > 0 && intl.formatMessage({ id: "shared_chat.count_videos", defaultMessage: "{count, plural, one {# video} other {# videos}}" }, { count: videos }),
    audio > 0 && intl.formatMessage({ id: "shared_chat.count_audio", defaultMessage: "{count, plural, one {# audio file} other {# audio files}}" }, { count: audio }),
  ].filter((part): part is string => Boolean(part))
  return parts.length
    ? intl.formatMessage(
        { id: "shared_chat.summary", defaultMessage: "A chat with Postory Agent: {items}" },
        { items: intl.formatList(parts, { type: "unit" }) },
      )
    : intl.formatMessage({ id: "shared_chat.summary_empty", defaultMessage: "A chat with Postory Agent" })
}

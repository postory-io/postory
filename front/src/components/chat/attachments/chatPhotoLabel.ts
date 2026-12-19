import type { IntlShape } from "react-intl"

import type { ChatPhoto } from "@/types/session"

/** A chat file's kind: what its name says and the words name it by ("Photo 5", "Video 6", "Audio 7"). */
export type ChatFileKind = "photo" | "video" | "audio"

export const chatFileKind = (file: { video?: boolean; audio?: boolean } | null): ChatFileKind =>
  file?.audio ? "audio" : file?.video ? "video" : "photo"

/** A chat file's name by its kind and number (one counter for the whole chat): "Photo 3", "Video 4", "Audio 5". */
export function chatFileName(kind: ChatFileKind, n: number | null | undefined, intl: IntlShape): string {
  if (kind === "audio") return n
    ? intl.formatMessage({ id: "chat.attach.audio_n", defaultMessage: "Audio {n}" }, { n })
    : intl.formatMessage({ id: "chat.attach.audio", defaultMessage: "Audio" })
  if (kind === "video") return n
    ? intl.formatMessage({ id: "chat.attach.video_n", defaultMessage: "Video {n}" }, { n })
    : intl.formatMessage({ id: "chat.attach.video", defaultMessage: "Video" })
  return n
    ? intl.formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n })
    : intl.formatMessage({ id: "chat.attach.photo", defaultMessage: "Photo" })
}

/** A chat file's name by its number: "Photo 3", "Video 2", "Audio 4". */
export function chatPhotoName(photo: ChatPhoto | null, intl: IntlShape): string {
  return chatFileName(chatFileKind(photo), photo?.n, intl)
}

/** Its name and, when an element brought it, that item's `@slug`: "Photo 3 · @logo". */
export function chatPhotoLabel(photo: ChatPhoto | null, intl: IntlShape): string {
  const name = chatPhotoName(photo, intl)
  return photo?.element ? `${name} · @${photo.element.slug}` : name
}

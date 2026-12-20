import { useIntl } from "react-intl"
import { toast } from "sonner"

import { copyText } from "@/lib/copyText"
import { calendarPostUrl } from "@/lib/postsListUrl"
import { reportClientError } from "@/lib/reportClientError"

/** Copy link: the post's own address in the app, for its owner only (Share preview makes the one anyone opens). */
export function useCopyPostLink() {
  const { formatMessage } = useIntl()
  return {
    label: formatMessage({ id: "posts.copy_link.label", defaultMessage: "Copy link" }),
    hint: formatMessage({ id: "posts.copy_link.hint", defaultMessage: "Opens the post in your account only. Paste it in the chat to work on the post." }),
    copy: async (postId: string) => {
      try {
        await copyText(`${window.location.origin}${calendarPostUrl(postId)}`)
        toast.success(formatMessage({ id: "posts.copy_link.copied", defaultMessage: "Link copied" }))
      } catch (error) {
        reportClientError("[copyPostLink] Failed to copy a post's link", error)
        toast.error(formatMessage({ id: "posts.copy_link.failed", defaultMessage: "Couldn't copy the link" }))
      }
    },
  }
}

import { useIntl } from "react-intl"

/**
 * Why the ghost-post toggle is off: ghost posts are Threads-only, text-only and
 * single-part. One source for every composer and card that shows the toggle.
 */
export function useGhostDisabledReason(isThread: boolean, hasMedia: boolean): string | null {
  const intl = useIntl()
  if (isThread) {
    return intl.formatMessage({ id: "posts.ghost.no_threads", defaultMessage: "Ghost posts can't be threads" })
  }
  if (hasMedia) {
    return intl.formatMessage({ id: "posts.ghost.text_only", defaultMessage: "Ghost posts are text-only" })
  }
  return null
}

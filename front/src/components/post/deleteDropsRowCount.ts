import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

/** The delivery records "Delete permanently" would really drop (the List's card,
 *  the calendar's archived card). The Archive's delete (a card with no delivery on
 *  it) is refused while a row went out, so it promises none then; the server keeps
 *  them (`deletePost` `undeliveredOnly`). */
export function deleteDropsRowCount(
  post: Pick<Post, "publishedAt">,
  scheduledPosts?: readonly Pick<ScheduledPost, "status" | "publishedPartCount">[],
): number {
  const rows = scheduledPosts ?? []
  if (!post.publishedAt && rows.some((row) => row.status === "published" || row.publishedPartCount > 0)) return 0
  return rows.length
}

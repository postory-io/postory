/**
 * "Publish — choose accounts" on a calendar card (a draft for several accounts)
 * opens that post's composer through the card's plain open handler, which every
 * calendar view passes on as `(item) => void`. This one-shot mark tells the
 * composer that opens next for that post that Publish now was asked, so its
 * accounts open under Publish now (`initialPublishNow`) — every other open puts
 * them under Schedule.
 */
let marked: string | null = null

export function markPublishIntent(postId: string): void {
  marked = postId
}

/** True once when `postId` was marked; any read clears the mark. */
export function takePublishIntent(postId: string): boolean {
  const hit = marked === postId
  marked = null
  return hit
}

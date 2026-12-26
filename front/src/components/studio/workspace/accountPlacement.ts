import type { SessionPostPlacement } from "@/types/session"

/**
 * Where one account of a Studio card stands — its version tab's status line and dot.
 * A card goes out one account at a time (published on X, still unplaced on Bluesky):
 * the account the card already went out to, is going out to or reached only in part
 * (`placement.sent`) reads that; one the card's placement names reads the placement;
 * any other account is not placed (`null`): its tab offers the card's own actions.
 * No account (a one-account card): the card's placement as it is.
 */
export function placementFor(
  placement: SessionPostPlacement | null | undefined,
  accountId?: string | null,
): SessionPostPlacement | null {
  if (!placement) return null
  if (!accountId) return placement
  const sent = placement.sent?.[accountId]
  if (sent) {
    return {
      state: sent === "partial" ? "failed" : sent,
      at: null,
      connectionIds: [accountId],
      postId: placement.postId,
      ...(placement.publishedPostId ? { publishedPostId: placement.publishedPostId } : {}),
      ...(sent === "partial" ? { partial: true } : {}),
      ...(placement.waiting?.[accountId] ? { waiting: { [accountId]: placement.waiting[accountId] } } : {}),
      ...(placement.stoppable?.[accountId] ? { stoppable: { [accountId]: placement.stoppable[accountId] } } : {}),
    }
  }
  const names = placement.connectionIds
  if (names.length > 0 && !names.includes(accountId)) return null
  return {
    ...placement,
    connectionIds: names.length > 0 ? [accountId] : [],
    ...(placement.times ? { times: placement.times.filter((time) => time.connectionId === accountId) } : {}),
    waiting: placement.waiting?.[accountId] ? { [accountId]: placement.waiting[accountId] } : undefined,
    stoppable: placement.stoppable?.[accountId] ? { [accountId]: placement.stoppable[accountId] } : undefined,
    sent: undefined,
  }
}

/**
 * What the card's status line says on an account's version tab: every account the
 * card is queued or scheduled to ("Queued · Wed 8:00 PM · X, Bluesky"), never only the
 * shown tab's (the Bluesky tab read "Queued · … · Bluesky" for a post queued
 * to X too). An account already out, or one the placement does not name, reads its own
 * standing (`placementFor`), as its tab's actions do.
 */
export function placementLine(
  placement: SessionPostPlacement | null | undefined,
  accountId?: string | null,
): SessionPostPlacement | null {
  const own = placementFor(placement, accountId)
  if (!placement || !own || !accountId || placement.sent?.[accountId]) return own
  if (own.state !== placement.state || !placement.connectionIds.includes(accountId)) return own
  const out = (id: string) => !!placement.sent?.[id]
  return {
    ...placement,
    connectionIds: placement.connectionIds.filter((id) => !out(id)),
    ...(placement.times ? { times: placement.times.filter((time) => !out(time.connectionId)) } : {}),
    sent: undefined,
  }
}

/** Whether another of the card's accounts is already placed or out: a Queue then acts on the shown account alone. */
export function anotherAccountPlaced(placement: SessionPostPlacement | null | undefined, accountId: string): boolean {
  if (!placement) return false
  if (Object.keys(placement.sent ?? {}).some((id) => id !== accountId)) return true
  return placement.state !== "draft_saved" && placement.connectionIds.some((id) => id !== accountId)
}

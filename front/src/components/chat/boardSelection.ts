import type { SessionDetail, SessionPost } from "@/types/session"

type SelectionSource = Pick<SessionDetail, "posts" | "selectedPostId" | "selectedPostIds">

/**
 * The selected posts still on the board, in board order — what the server holds, whatever the
 * board's size (a Recreate's target, a toggle's starting point). A selection off the board (the
 * post a Recreate is replacing, an archived id) is none.
 */
export function storedSelection(session: SelectionSource | null | undefined): string[] {
  if (!session) return []
  const stored = new Set(session.selectedPostIds?.length ? session.selectedPostIds : session.selectedPostId ? [session.selectedPostId] : [])
  return session.posts.filter((post) => stored.has(post.id)).map((post) => post.id)
}

/**
 * The ticked posts the chat shows and acts on: `storedSelection`, and none on a board of
 * fewer than two posts — one post shows no checkbox, so a selection it holds is hidden and selects nothing.
 */
export function boardSelection(session: SelectionSource | null | undefined): string[] {
  if (!session || session.posts.length < 2) return []
  return storedSelection(session)
}

/** `ids` in board order, each once, only those on the board. */
export function inBoardOrder(posts: SessionPost[], ids: readonly string[]): string[] {
  const wanted = new Set(ids)
  return posts.filter((post) => wanted.has(post.id)).map((post) => post.id)
}

/** The 1-based board numbers of `ids` (board order). */
export function selectionNumbers(posts: SessionPost[], ids: readonly string[]): number[] {
  const wanted = new Set(ids)
  return posts.flatMap((post, index) => (wanted.has(post.id) ? [index + 1] : []))
}

/** The session with `ids` as its selection, the way the server writes it: one post the single id, several the list. */
export function withSelection<T extends SelectionSource>(session: T, ids: readonly string[]): T {
  return { ...session, selectedPostIds: [...ids], selectedPostId: ids.length === 1 ? ids[0] : null }
}

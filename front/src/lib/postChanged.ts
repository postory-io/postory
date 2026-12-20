/**
 * "This saved post changed": said once by whoever changed it — the post window after a save, a chat that read back a
 * change of its board — and heard by every view that shows it, in this tab and the browser's others. A listener
 * re-reads the post; a re-read never says it again, or two tabs would send it round for ever.
 */
export interface PostChanged {
  postId: string
  /** Who said it, so it does not answer itself (`newPostChangeSource`). */
  from?: string
}

type Listener = (change: PostChanged) => void

export const POST_CHANGED_CHANNEL = "postory-post-changed"

const listeners = new Set<Listener>()
/** This tab's one channel, open while anything listens: it never hears its own messages, so no listener hears twice. */
let channel: BroadcastChannel | null = null

function openChannel(): BroadcastChannel | null {
  return typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(POST_CHANGED_CHANNEL)
}

let nextSource = 0
/** An id for one view (a post window, a chat) across this browser's tabs. */
export function newPostChangeSource(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}-${++nextSource}`
}

export function notifyPostChanged(change: PostChanged): void {
  ;[...listeners].forEach((listener) => listener(change))
  const sender = channel ?? openChannel()
  sender?.postMessage(change)
  if (sender !== channel) sender?.close()
}

export function onPostChanged(listener: Listener): () => void {
  listeners.add(listener)
  if (!channel) {
    channel = openChannel()
    if (channel) {
      channel.onmessage = (event: MessageEvent<Partial<PostChanged> | null>) => {
        const { postId, from } = event.data ?? {}
        if (typeof postId === "string") [...listeners].forEach((hear) => hear({ postId, from }))
      }
    }
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size > 0) return
    channel?.close()
    channel = null
  }
}

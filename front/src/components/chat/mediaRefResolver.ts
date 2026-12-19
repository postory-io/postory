import { defaultUrlTransform } from "react-markdown"
import { MEDIA_REFS_PER_CALL, type MediaRefItem, type MediaRefSaved } from "@/services/sessionMediaRefs"

/**
 * A chat reply shows a file by a ref, never by a URL the model copied: a connector's file
 * `![name](2)` (its result's refs line) or a library file `![name](<file id>)`. The chat resolves
 * each against the user's own connector results of this chat and their own library
 * (`GET /api/sessions/{id}/media-refs`), so the link it then loads is never one the model composed — the
 * reason it may auto-load where any other model URL stays on `classifyChatMedia`.
 */
const CONNECTOR_REF = /^[0-9a-f]{8}:\d{1,2}$/i
const FILE_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export function isMediaRef(src: string | undefined): src is string {
  const value = (src ?? "").trim()
  return CONNECTOR_REF.test(value) || FILE_ID.test(value)
}

/**
 * react-markdown's default drops:2` (it reads as an unknown scheme): the two ref shapes pass
 * as they are, every other URL takes the default. Module scope: a stable identity for react-markdown.
 */
export function chatUrlTransform(url: string): string {
  return isMediaRef(url) ? url.trim() : defaultUrlTransform(url)
}

export interface MediaRefResolver {
  /** The ref's file once resolved (null: not found), or undefined while it is not known yet. */
  peek(ref: string): MediaRefItem | null | undefined
  get(ref: string): Promise<MediaRefItem | null>
  /** Saves a connector ref's file to the user's Media (its "Save to Media" and "Add as element"); absent: no save. */
  save?: (ref: string) => Promise<MediaRefSaved>
}

/**
 * One chat's resolver: the refs asked for in one render (a message's, a reloaded chat's) go out together in
 * calls of at most `MEDIA_REFS_PER_CALL`, and each answer is kept for the chat's life. A failed call is
 * reported and its refs read as not found until they are asked again.
 */
export function createMediaRefResolver(
  fetchRefs: (refs: string[]) => Promise<MediaRefItem[]>,
  saveRef?: (ref: string) => Promise<MediaRefSaved>,
): MediaRefResolver {
  const known = new Map<string, MediaRefItem | null>()
  const asked = new Map<string, Promise<MediaRefItem | null>>()
  let queue: { ref: string; done: (item: MediaRefItem | null) => void }[] = []

  const flush = () => {
    const batch = queue
    queue = []
    for (let i = 0; i < batch.length; i += MEDIA_REFS_PER_CALL) {
      const part = batch.slice(i, i + MEDIA_REFS_PER_CALL)
      fetchRefs(part.map((p) => p.ref)).then(
        (items) => {
          const byRef = new Map(items.map((item) => [item.ref, item]))
          for (const p of part) {
            const item = byRef.get(p.ref) ?? null
            known.set(p.ref, item)
            p.done(item)
          }
        },
        (error: unknown) => {
          console.error("Chat media refs could not be resolved", error)
          for (const p of part) {
            asked.delete(p.ref)
            p.done(null)
          }
        },
      )
    }
  }

  return {
    save: saveRef,
    peek: (ref) => known.get(ref),
    get(ref) {
      const kept = asked.get(ref)
      if (kept) return kept
      const promise = new Promise<MediaRefItem | null>((done) => {
        if (queue.length === 0) setTimeout(flush, 0)
        queue.push({ ref, done })
      })
      asked.set(ref, promise)
      return promise
    },
  }
}

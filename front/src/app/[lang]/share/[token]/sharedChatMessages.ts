import type { MediaRefResolver } from "@/components/chat/mediaRefResolver"
import type { SharedChat, SharedChatAction, SharedChatMedia, SharedChatMessage } from "@/services/chatShareLinks"
import type { MediaRefItem } from "@/services/sessionMediaRefs"
import type { ChatMessage } from "@/types/session"

/** The public answer's messages as the chat's own list draws them; media, pages and actions are drawn beside it. */
export function toChatMessages(messages: SharedChatMessage[]): ChatMessage[] {
  return messages.map((message, index) => ({
    type: message.role,
    content: message.content ?? "",
    timestamp: message.sent_at,
    documents: message.documents.map((d, n) => ({ id: `${index}-${n}`, name: d.name, pages: d.pages })),
    kbSources: message.sources.map((s, n) => ({
      sourceId: `${index}-${n}`, title: s.title ?? "", url: s.url, tags: [],
    })),
  }))
}

/** The files the replies show by a ref, answered at once from the page's own data: nothing is fetched or saved. */
export function sharedRefs(messages: SharedChatMessage[]): MediaRefResolver {
  const files = new Map<string, MediaRefItem>()
  for (const message of messages) {
    for (const file of message.files ?? []) {
      files.set(file.ref, { ref: file.ref, url: file.url, kind: file.kind, host: file.host ?? "", name: file.name ?? null })
    }
  }
  const peek = (ref: string) => files.get(ref) ?? null
  return { peek, get: (ref) => Promise.resolve(peek(ref)) }
}

export type SharedVisual = SharedChatMedia & { url: string }

/** Every picture and video still there, in the chat's order: what the viewer steps through. One shown twice is there once. */
export function chatVisuals(chat: SharedChat): SharedVisual[] {
  const byUrl = new Map<string, SharedVisual>()
  for (const message of chat.messages) {
    for (const media of message.media) {
      if (media.kind === "audio" || !media.url) continue
      // The made one carries the words it was made from.
      if (!byUrl.has(media.url) || media.made) byUrl.set(media.url, { ...media, url: media.url })
    }
  }
  return [...byUrl.values()]
}

/** What an action row says first: what the reply did, or where each of its posts ended up. */
export type ActionLabel =
  | "draft_saved" | "scheduled" | "queued" | "moved" | "cancelled" | "archived" | "restored"
  | "publishing" | "published" | "failed" | "sent" | "scheduled_cancelled"

export interface ActionRow {
  key: string
  label: ActionLabel
  at: string | null
  post: number | null
  accounts: SharedChatAction["accounts"]
  url: string | null
  /** How many the same: five posts cancelled in one reply, none of them named, are one row. */
  count: number
}

function labelOf(action: SharedChatAction): ActionLabel | null {
  if (action.action === "opened") return null // the owner's own screen, nothing to a reader
  // Its accounts' outcomes are gone with their deliveries: only that it was sent is sure.
  if (action.action === "published") return action.current === "failed" ? "failed" : "sent"
  if (action.current === "cancelled" && (action.action === "scheduled" || action.action === "queued")) {
    return "scheduled_cancelled"
  }
  return action.current ?? action.action
}

const accountKey = (account: SharedChatAction["accounts"][number]) => `${account.platform}:${account.handle || account.display_name}`

/** A reply's actions as rows: one per published account (its live link), one per action otherwise. */
export function actionRows(actions: SharedChatAction[]): ActionRow[] {
  const rows = new Map<string, ActionRow>()
  const add = (row: Omit<ActionRow, "key" | "count">) => {
    const key = JSON.stringify(row)
    const same = rows.get(key)
    if (same) same.count += 1
    else rows.set(key, { ...row, key, count: 1 })
  }
  for (const action of actions) {
    const post = action.on_post ?? null
    for (const delivery of action.deliveries) {
      add({ label: delivery.status, at: null, post, accounts: [delivery.account], url: delivery.url ?? null })
    }
    const label = labelOf(action)
    if (!label) continue
    if (action.deliveries.length === 0) {
      add({ label, at: action.at ?? null, post, accounts: action.accounts, url: null })
      continue
    }
    // Scheduled on several accounts, one of them live already: the others still say where they stand.
    const live = new Set(action.deliveries.map((d) => accountKey(d.account)))
    const rest = action.accounts.filter((a) => !live.has(accountKey(a)))
    if (rest.length && label !== "sent" && label !== "published") {
      add({ label, at: action.at ?? null, post, accounts: rest, url: null })
    }
  }
  return [...rows.values()]
}

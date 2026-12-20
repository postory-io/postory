import { readLastPick, setLastModel } from "@/components/media/aiImageMemory"
import { loadPreferences, savePreferences } from "@/hooks/chatInputPreferences"
import { readComposerVideo, setVideoModel } from "@/lib/aiVideoMemory"
import { safeLocalStorage } from "@/lib/safeStorage"
import { getCreatorSettings, updateCreatorSettings } from "@/services/creator-settings"
import type { AiModels } from "@/types/creator-settings"

/**
 * The AI models the user chose as theirs, one for text, images and videos: the account keeps them
 * (`agent_preferences.ai_models`), so a model named in Claude, ChatGPT or a chat is the one picked here, and a pick
 * here is the one they use.
 *
 * The pickers go on reading the browser's memory (`aiImageMemory`, `aiVideoMemory`, the composer's preferences); this
 * module keeps it level with the account. `syncSavedModels` takes what the server sent (with the user, after a chat
 * turn, when the tab is looked at again) and writes only what changed there since the last time, then tells the open
 * pickers (`onSavedModels`). `saveModel` sends a pick of the user's; one made for a single message, an example's or a
 * remade picture's is none.
 */
const SYNCED_KEY = "postory.ai_models.synced"
const EVENT = "postory:saved-models"
/** The image model everybody started with until 2026-12-20: remembered by each Generate, so no choice of the user's. */
const OLD_IMAGE_DEFAULT = "bytedance-seed/seedream-5-5"
const REFRESH_MS = 15_000

export type ModelKind = keyof AiModels
const KINDS: readonly ModelKind[] = ["text", "image", "video"]

interface Synced extends AiModels {
  userId: string
}

let currentUserId: string | null = null
/** Picks on their way to the server: an answer read meanwhile may be older than them. */
let saving = 0
/** An answer that came meanwhile and was left unread: read again once the picks are saved. */
let missed = false
let refreshedAt = 0

function readSynced(): Synced | null {
  try {
    const kept = JSON.parse(safeLocalStorage.getItem(SYNCED_KEY) ?? "null") as Synced | null
    return kept && typeof kept.userId === "string" ? kept : null
  } catch {
    return null
  }
}

function writeSynced(next: Synced): void {
  safeLocalStorage.setItem(SYNCED_KEY, JSON.stringify(next))
}

/** The text model the account keeps, as last read here; null: Postory's default. */
export function savedTextModel(): string | null {
  return readSynced()?.text ?? null
}

/** `listener` runs when a model changed on the account (an AI app, a chat's words, another tab); answers its remover. */
export function onSavedModels(listener: () => void): () => void {
  window.addEventListener(EVENT, listener)
  return () => window.removeEventListener(EVENT, listener)
}

function apply(kind: ModelKind, model: string | null): void {
  if (kind === "image") setLastModel(model)
  else if (kind === "video") setVideoModel(model)
  else if (!model) {
    const prefs = loadPreferences("posts")
    if (prefs?.selectedModel) savePreferences("posts", { ...prefs, selectedModel: null })
  }
}

/** What this browser remembered before the account kept it: the user's own picks, taken to it once. */
function picksBefore(): AiModels {
  const text = loadPreferences("posts")?.selectedModel
  const image = readLastPick().model
  return {
    text: text?.picked ? text.slug : null,
    image: image === OLD_IMAGE_DEFAULT ? null : image,
    video: readComposerVideo().model,
  }
}

export function syncSavedModels(userId: string, server: Partial<AiModels> | null | undefined): void {
  currentUserId = userId
  if (!server) return
  if (saving > 0) {
    missed = true
    return
  }
  const kept = readSynced()
  const next: Synced = { userId, text: server.text ?? null, image: server.image ?? null, video: server.video ?? null }
  const before = kept ? null : picksBefore()
  const same = kept?.userId === userId ? kept : null
  const changed = KINDS.filter((kind) => (same ? same[kind] !== next[kind] : !(before?.[kind] && !next[kind])))
  writeSynced(next)
  changed.forEach((kind) => apply(kind, next[kind]))
  if (changed.length) window.dispatchEvent(new Event(EVENT))
  if (before) KINDS.forEach((kind) => { if (before[kind] && !next[kind]) void saveModel(kind, before[kind]) })
}

/** A pick of the user's, kept on the account; null gives the kind back to Postory's default. A failed save leaves the
 * pick in this browser alone. */
export async function saveModel(kind: ModelKind, model: string | null): Promise<void> {
  const kept = readSynced()
  if (!currentUserId || (kept?.userId === currentUserId && kept[kind] === model)) return
  const userId = currentUserId
  saving += 1
  try {
    await updateCreatorSettings({ ai_models: { [kind]: model } })
    const now = readSynced()
    writeSynced({ ...(now?.userId === userId ? now : { text: null, image: null, video: null }), userId, [kind]: model })
  } catch {
    // The pick works here; the account keeps the earlier one.
  } finally {
    saving -= 1
    if (missed && saving === 0) {
      missed = false
      void refreshSavedModels()
    }
  }
}

/** Read the account's models again: after a chat turn (its words may have named one), and when the tab is looked at
 * again (`soon`: at most once in a while). */
export async function refreshSavedModels({ soon = false }: { soon?: boolean } = {}): Promise<void> {
  const userId = currentUserId
  if (!userId || (soon && Date.now() - refreshedAt < REFRESH_MS)) return
  refreshedAt = Date.now()
  try {
    const { agent_preferences } = await getCreatorSettings()
    if (currentUserId === userId) syncSavedModels(userId, agent_preferences.ai_models)
  } catch {
    // Read again next time.
  }
}

import { safeLocalStorage } from "@/lib/safeStorage"

/**
 * The last image model, shape and resolution tier the user picked:
 * what the post dialog and the composer's image settings start with, and what a chat message
 * sends as its `image_defaults`. Read in an effect or an event, never while
 * rendering (frontend.md: no render-time localStorage).
 */
const LAST_PICK_KEY = "postory.ai_image.last_pick"

export interface AiImagePick {
  model: string | null
  aspect: string | null
  /** "1K" | "2K" | "4K": kept across models; a model without it draws its default. */
  resolution: string | null
}

export function readLastPick(): AiImagePick {
  try {
    const parsed = JSON.parse(safeLocalStorage.getItem(LAST_PICK_KEY) ?? "null") as { model?: unknown; aspect?: unknown; resolution?: unknown } | null
    return {
      model: typeof parsed?.model === "string" ? parsed.model : null,
      aspect: typeof parsed?.aspect === "string" ? parsed.aspect : null,
      resolution: typeof parsed?.resolution === "string" ? parsed.resolution : null,
    }
  } catch {
    return { model: null, aspect: null, resolution: null }
  }
}

/** Remember a pick; an absent field keeps the one remembered. */
export function rememberPick(model: string | null, aspect: string | null, resolution: string | null = null): void {
  const last = readLastPick()
  safeLocalStorage.setItem(LAST_PICK_KEY, JSON.stringify({
    model: model ?? last.model, aspect: aspect ?? last.aspect, resolution: resolution ?? last.resolution,
  }))
}

/** The model the account keeps as the user's (`lib/savedModels`); null: none, the shape and tier stay. */
export function setLastModel(model: string | null): void {
  safeLocalStorage.setItem(LAST_PICK_KEY, JSON.stringify({ ...readLastPick(), model }))
}

/** A message's `image_defaults`: the remembered pick, or none before the first one. A remembered shape is the user's pick. */
export function imageDefaults(): { model?: string; aspect?: string; aspectPicked?: boolean; resolution?: string } | undefined {
  const { model, aspect, resolution } = readLastPick()
  if (!model && !aspect && !resolution) return undefined
  return { ...(model ? { model } : {}), ...(aspect ? { aspect, aspectPicked: true } : {}), ...(resolution ? { resolution } : {}) }
}

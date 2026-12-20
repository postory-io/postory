import { safeLocalStorage } from "@/lib/safeStorage"
import type { VideoDefaults } from "@/types/session"

/**
 * The last video settings the user generated with: what the next
 * Generate video dialog starts with. Read in an effect or an event, never while
 * rendering (frontend.md: no render-time localStorage).
 */
const LAST_PICK_KEY = "postory.ai_video.last_pick"
/** The chat composer's Video pill: what a video the chat makes is made with. */
const COMPOSER_KEY = "postory.ai_video.composer"

/**
 * `model` is kept as it was picked: a local subscription's model stays
 * remembered while its provider is off, and the readers hold it as an unavailable choice, never a paid model swapped in.
 */
export interface AiVideoPick {
  model: string | null
  aspect: string | null
  duration: number | null
  resolution: string | null
  sound: boolean | null
}

const EMPTY: AiVideoPick = { model: null, aspect: null, duration: null, resolution: null, sound: null }

const str = (v: unknown) => (typeof v === "string" ? v : null)

function parsePick(parsed: Record<string, unknown>): AiVideoPick {
  return {
    model: str(parsed.model),
    aspect: str(parsed.aspect),
    duration: typeof parsed.duration === "number" ? parsed.duration : null,
    resolution: str(parsed.resolution),
    sound: typeof parsed.sound === "boolean" ? parsed.sound : null,
  }
}

function readJson(key: string): Record<string, unknown> | null {
  try {
    const parsed = JSON.parse(safeLocalStorage.getItem(key) ?? "null") as unknown
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : null
  } catch {
    return null
  }
}

export function readVideoPick(): AiVideoPick {
  const parsed = readJson(LAST_PICK_KEY)
  return parsed ? parsePick(parsed) : EMPTY
}

export function rememberVideoPick(pick: AiVideoPick): void {
  safeLocalStorage.setItem(LAST_PICK_KEY, JSON.stringify(pick))
}

/** The composer's video settings: a model the user picked and its settings —
 * never a message's files (its photos, videos and audio are attachments; the agent reads their roles from the words).
 * Never picked (or cleared), none — the pill reads "AI Video". */
export function readComposerVideo(): AiVideoPick {
  const parsed = readJson(COMPOSER_KEY)
  return parsed ? parsePick(parsed) : EMPTY
}

/** The pill's ×: the model and its settings forgotten, the pill back to "AI Video". */
export function forgetComposerVideo(): void {
  safeLocalStorage.removeItem(COMPOSER_KEY)
}

export function rememberComposerVideo(pick: AiVideoPick): void {
  const { model, aspect, duration, resolution, sound } = pick
  safeLocalStorage.setItem(COMPOSER_KEY, JSON.stringify({ model, aspect, duration, resolution, sound }))
}

/** The model the account keeps as the user's (`lib/savedModels`), for the composer and the Generate window; null: none
 * (the pill back to "AI Video"). The other settings stay: each model takes its nearest. */
export function setVideoModel(model: string | null): void {
  rememberVideoPick({ ...readVideoPick(), model })
  if (model) rememberComposerVideo({ ...readComposerVideo(), model })
  else forgetComposerVideo()
}

/**
 * A chat message's `video_defaults`: the composer's video settings, what a
 * video the user asks for in words is made with (words that name one win). Undefined when
 * nothing is picked: the server's defaults. The message's files ride its attachments.
 */
export function videoDefaults(): VideoDefaults | undefined {
  const pick = readComposerVideo()
  const out: VideoDefaults = {
    ...(pick.model ? { model: pick.model } : {}),
    ...(pick.aspect ? { aspect: pick.aspect } : {}),
    ...(pick.duration ? { durationS: pick.duration } : {}),
    ...(pick.resolution ? { resolution: pick.resolution } : {}),
    ...(pick.sound != null ? { sound: pick.sound } : {}),
  }
  return Object.keys(out).length ? out : undefined
}

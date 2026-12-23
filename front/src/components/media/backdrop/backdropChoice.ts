import type { IntlShape } from "react-intl"

import { apiErrorText } from "@/lib/apiErrorText"
import {
  BACKDROP_DEFAULTS, BACKDROP_SHADOWS, BACKDROP_SHAPES, CORNERS_MAX, PADDING_MAX,
  type BackdropSettings, type BackdropShadow, type BackdropShape,
} from "@/lib/backdropGeometry"
import { safeLocalStorage } from "@/lib/safeStorage"
import { ApiError } from "@/services/api"
import { backdropPresetUrl, type BackdropRecipe } from "@/services/backdrops"

/** Where a chosen background came from (`backdrop_applied`); `kept`: the one the image is on already. */
export type BackdropKind = "element" | "media" | "upload" | "generated" | "preset" | "kept"

/** The shared segments, a finger's height on a phone. */
export const TOUCH_SEGMENTS = "max-md:[&>button]:min-h-11"

export interface BackdropChoice {
  /** What the server takes: a Media image's id, or `preset:<name>`. */
  ref: string
  url: string
  kind: BackdropKind
  width?: number | null
  height?: number | null
}

export interface BackdropStart {
  choice: BackdropChoice | null
  settings: BackdropSettings
}

/** What an image on a background has now; no choice when its background file was deleted. */
export function startFromRecipe(recipe: BackdropRecipe): BackdropStart {
  const { shape, padding, corners, shadow, preset, background_id: id, background_url: url } = recipe
  const choice: BackdropChoice | null = preset
    ? { ref: `preset:${preset}`, url: backdropPresetUrl(preset), kind: "kept" }
    : id && url ? { ref: id, url, kind: "kept" } : null
  return { choice, settings: { shape, padding, corners, shadow } }
}

const storageKey = (userId: string) => `postory-backdrop-last:${userId}`

const percent = (value: unknown, max: number, fallback: number) =>
  typeof value === "number" && Number.isFinite(value) ? Math.min(max, Math.max(0, Math.round(value))) : fallback

/** The background and settings applied last in this browser; the defaults and no background when there are none. */
export function rememberedStart(userId: string | null): BackdropStart {
  const none: BackdropStart = { choice: null, settings: BACKDROP_DEFAULTS }
  const raw = userId ? safeLocalStorage.getItem(storageKey(userId)) : null
  if (!raw) return none
  try {
    const saved = JSON.parse(raw) as { choice?: Partial<BackdropChoice> | null; settings?: Partial<BackdropSettings> } | null
    const settings = saved?.settings ?? {}
    const choice = saved?.choice
    const kind = choice?.kind
    return {
      choice: choice && typeof choice.ref === "string" && typeof choice.url === "string"
        ? { ref: choice.ref, url: choice.url, kind: kind === "element" || kind === "preset" ? kind : "media" }
        : null,
      settings: {
        shape: BACKDROP_SHAPES.includes(settings.shape as BackdropShape) ? settings.shape as BackdropShape : BACKDROP_DEFAULTS.shape,
        padding: percent(settings.padding, PADDING_MAX, BACKDROP_DEFAULTS.padding),
        corners: percent(settings.corners, CORNERS_MAX, BACKDROP_DEFAULTS.corners),
        shadow: BACKDROP_SHADOWS.includes(settings.shadow as BackdropShadow) ? settings.shadow as BackdropShadow : BACKDROP_DEFAULTS.shadow,
      },
    }
  } catch {
    return none
  }
}

/** `choice` null: the background is gone, its settings stay. */
export function rememberBackdrop(userId: string | null, choice: BackdropChoice | null, settings: BackdropSettings) {
  if (!userId) return
  const kept = choice && { ref: choice.ref, url: choice.url, kind: choice.ref.startsWith("preset:") ? "preset" : choice.kind === "element" ? "element" : "media" }
  safeLocalStorage.setItem(storageKey(userId), JSON.stringify({ choice: kept, settings }))
}

/** The chosen background can't be used: another must be picked. */
export const isBackgroundRefusal = (err: unknown) =>
  err instanceof ApiError && ["background_not_found", "background_gone", "background_unreadable"].includes(err.code ?? "")

/** A refusal in the window's own words: what is wrong and what to do. */
export function backdropErrorText(err: unknown, intl: IntlShape): string {
  switch (err instanceof ApiError ? err.code : null) {
    case "image_animated":
      return intl.formatMessage({ id: "backdrop.error.animated", defaultMessage: "An animated image can’t go on a background." })
    case "image_unreadable":
      return intl.formatMessage({ id: "backdrop.error.unreadable", defaultMessage: "This image can’t be read. Try another file." })
    case "image_too_large":
      return intl.formatMessage({ id: "backdrop.error.too_large", defaultMessage: "This image or its background is too large. Try a smaller one." })
    case "background_not_found":
    case "background_gone":
      return intl.formatMessage({ id: "backdrop.error.background_gone", defaultMessage: "That background was deleted. Choose another one." })
    case "background_unreadable":
      return intl.formatMessage({ id: "backdrop.error.background_unreadable", defaultMessage: "That background can’t be read. Choose another one." })
    case "original_gone":
      return intl.formatMessage({ id: "backdrop.original_gone_hint", defaultMessage: "Its background can’t be changed or removed without it." })
    case "image_not_found":
      return intl.formatMessage({ id: "backdrop.error.not_found", defaultMessage: "This image was deleted." })
    case "media_library_full":
      return intl.formatMessage({ id: "backdrop.error.library_full", defaultMessage: "Your media library is full. Free up space, then try again." })
    default:
      return apiErrorText(err, intl) ?? intl.formatMessage({ id: "backdrop.error.failed", defaultMessage: "Something went wrong. Try again." })
  }
}

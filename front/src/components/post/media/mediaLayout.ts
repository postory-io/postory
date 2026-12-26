/**
 * How a post's media lay out, the way the networks show them:
 * one item at its own shape held in the network's range; two to four as a
 * mosaic in a fixed box; more as a "+N" tile or a sideways strip. Pure: the
 * renderer (`PostMediaLayout`) draws what this returns.
 *
 * Sources: Bluesky social-app (`AutoSizedImage`, `ImageLayoutGrid`),
 * Mastodon (`media_gallery`), the X, Threads, LinkedIn and Meta feeds.
 */

import type { CSSProperties } from "react"
import type { MediaKind } from "@/types/post"

export type MediaPresetId =
  | "x" | "bluesky" | "threads" | "linkedin" | "facebook" | "instagram" | "tiktok"
  | "pinterest" | "snapchat" | "google_business" | "mastodon" | "telegram" | "discord" | "youtube"
/** card: a list's cap; full: the network's own size (a preview); editor: small enough to sit whole beside the text being written. */
export type MediaDensity = "card" | "full" | "editor"

export interface MediaPreset {
  id: MediaPresetId
  /** One item: its width / height held in [min, max]; its box no taller than maxHeight (null: no cap). */
  single: { min: number; max: number; maxHeight: number | null }
  /** Outer corner radius, px. */
  radius: number
  /** Gap between tiles, px. */
  gap: number
  /**
   * Several items, nothing edited: a mosaic in a fixed box (X, Bluesky), a
   * hero and tiles by the first item's shape (LinkedIn, Facebook), a strip
   * (Threads), or one frame that swipes (Instagram, TikTok).
   */
  multi: "mosaic" | "hero" | "facebook" | "strip" | "frame"
  /** The most tiles a grid shows; the last of them says "+N" for the rest. */
  maxTiles: number
  /** More items than the grid shows swipe sideways in a strip, with no "+N" tile (X, up to 20 photos). */
  stripPastMax?: boolean
  /** A mosaic's box (width / height) for 2, 3 and 4 items. */
  mosaic: [number, number, number]
  /** The strip: one row height (desktop, phone), each item `height × clamp(ratio, min, max)` wide. */
  strip: { height: number; phoneHeight: number; min: number; max: number }
  /** A fixed frame every item sits in, contained (TikTok's 9:16). */
  frame?: number
  /**
   * The frame fills its column, as the network's feed fills the screen: never
   * a narrow box beside empty space. Past its cap the box keeps the column's
   * width and the item sits whole over its own blur (TikTok).
   */
  fill?: boolean
  /** A card's height cap when not `CARD_MAX_HEIGHT` (a 9:16 feed needs more to read). */
  cardMaxHeight?: number
}

/** A card caps every box at this height, so a list stays scannable. */
export const CARD_MAX_HEIGHT = 420

/** The composer's editor caps every box at this height: the media sit whole under the text in its pane, never cut by it. */
export const EDITOR_MAX_HEIGHT = 240
/**
 * The editor's cap as CSS: 240px, and on a short screen the pane's own height
 * (a size container, `cqh`) less the text's three lines, never under 128px.
 * No pane container (a phone, where the page scrolls): the viewport's height.
 */
export const EDITOR_CAP = `min(${EDITOR_MAX_HEIGHT}px, max(128px, calc(100cqh - 6.5rem)))`

const STRIP = { height: 200, phoneHeight: 160, min: 3 / 4, max: 4 / 3 }

export const MEDIA_PRESETS: Record<MediaPresetId, MediaPreset> = {
  x: {
    id: "x", single: { min: 3 / 4, max: 2, maxHeight: 510 }, radius: 16, gap: 2,
    multi: "mosaic", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], stripPastMax: true,
    // Read on x.com 2026-12-13: each photo at its shape, no narrower than 9:16 and no wider than 1.18, the next one peeking in.
    strip: { height: 320, phoneHeight: 240, min: 9 / 16, max: 1.18 },
  },
  bluesky: {
    id: "bluesky", single: { min: 1 / 2, max: 2, maxHeight: 450 }, radius: 12, gap: 4,
    multi: "mosaic", maxTiles: 4, mosaic: [2, 2, 3 / 2], strip: STRIP,
  },
  threads: {
    id: "threads", single: { min: 1 / 2, max: 2, maxHeight: 430 }, radius: 8, gap: 8,
    multi: "strip", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9],
    strip: { height: 260, phoneHeight: 200, min: 3 / 4, max: 4 / 3 },
  },
  linkedin: {
    id: "linkedin", single: { min: 4 / 5, max: 1.91, maxHeight: null }, radius: 8, gap: 2,
    multi: "hero", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP,
  },
  facebook: {
    id: "facebook", single: { min: 2 / 3, max: 1.91, maxHeight: null }, radius: 8, gap: 2,
    multi: "facebook", maxTiles: 5, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP,
  },
  instagram: {
    id: "instagram", single: { min: 4 / 5, max: 1.91, maxHeight: null }, radius: 6, gap: 2,
    multi: "frame", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP,
  },
  tiktok: {
    id: "tiktok", single: { min: 9 / 16, max: 9 / 16, maxHeight: null }, radius: 12, gap: 2,
    multi: "frame", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP, frame: 9 / 16,
    fill: true, cardMaxHeight: 560,
  },
  // A Pin at its own shape, a tall one cut at 1:2.1 (Pinterest's longest); 2-5 images swipe.
  pinterest: {
    id: "pinterest", single: { min: 1 / 2.1, max: 2, maxHeight: null }, radius: 16, gap: 2,
    multi: "frame", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP,
  },
  // Snapchat: one full-screen 9:16 snap, as TikTok's.
  snapchat: {
    id: "snapchat", single: { min: 9 / 16, max: 9 / 16, maxHeight: null }, radius: 12, gap: 2,
    multi: "frame", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP, frame: 9 / 16,
    fill: true, cardMaxHeight: 560,
  },
  // A local post's one photo, cropped to 4:3 as Search and Maps show it.
  google_business: {
    id: "google_business", single: { min: 4 / 3, max: 4 / 3, maxHeight: null }, radius: 8, gap: 2,
    multi: "mosaic", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP,
  },
  // Mastodon's media gallery: several items in a 16:9 box (`media_gallery`), one at its shape.
  mastodon: {
    id: "mastodon", single: { min: 3 / 4, max: 2, maxHeight: 500 }, radius: 8, gap: 2,
    multi: "mosaic", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP,
  },
  // Telegram's album: a mosaic in the bubble, the rest of up to ten behind "+N".
  telegram: {
    id: "telegram", single: { min: 3 / 5, max: 2, maxHeight: 520 }, radius: 12, gap: 2,
    multi: "mosaic", maxTiles: 4, mosaic: [4 / 3, 1, 1], strip: STRIP,
  },
  // Discord's media grid: one at its shape, several as a tight mosaic.
  discord: {
    id: "discord", single: { min: 1 / 2, max: 2.4, maxHeight: 350 }, radius: 8, gap: 4,
    multi: "mosaic", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 1], strip: STRIP,
  },
  // YouTube's player: a 16:9 frame, a vertical video whole in it on black (a Short draws its own 9:16 frame).
  youtube: {
    id: "youtube", single: { min: 16 / 9, max: 16 / 9, maxHeight: null }, radius: 12, gap: 2,
    multi: "frame", maxTiles: 4, mosaic: [16 / 9, 16 / 9, 16 / 9], strip: STRIP, frame: 16 / 9,
  },
}

/** YouTube makes a Short of a vertical or square video up to three minutes long (YouTube, since 2024-10-15; CHANNELS youtube-plan decision 6). */
export const YOUTUBE_SHORT_MAX_SECONDS = 180

/**
 * Whether YouTube shows a video as a Short: vertical or square, and its length
 * known and at most three minutes. An unknown length or size is a regular video.
 */
export function isYouTubeShort(size: { width: number; height: number } | null, durationSeconds: number | null | undefined): boolean {
  if (!size || !size.width || !size.height) return false
  if (durationSeconds == null || !Number.isFinite(durationSeconds) || durationSeconds <= 0) return false
  return size.height >= size.width && durationSeconds <= YOUTUBE_SHORT_MAX_SECONDS
}

/** Several networks or none, and a calendar card: X's look, with "+N" past four where X itself swipes. */
export const DEFAULT_PRESET: MediaPreset = { ...MEDIA_PRESETS.x, stripPastMax: false, strip: STRIP }

/** The preset for a post's network; several networks or none take the default. */
export function presetFor(platform?: string | null): MediaPreset {
  return (platform && MEDIA_PRESETS[platform as MediaPresetId]) || DEFAULT_PRESET
}

/** `ratio` held in [min, max]. */
export function clampRatio(ratio: number, min: number, max: number): number {
  return Math.min(Math.max(ratio, min), max)
}

/** The shape an item takes until its size is known: a photo square, a video 16:9, an audio file 2:1 (it has none). */
export function placeholderRatio(kind: MediaKind): number {
  return kind === "video" ? 16 / 9 : kind === "audio" ? 2 : 1
}

/** One tile of a grid: its item and its place (1-based CSS grid lines). */
export interface LayoutTile {
  index: number
  col: number
  row: number
  colSpan: number
  rowSpan: number
}

export type MediaLayout =
  | {
      mode: "single"
      /** The box's width / height. */
      ratio: number
      /** The item's own shape is outside the range: a photo is cropped to the box. */
      cropped: boolean
      /** The item sits whole in the box over a blurred copy of itself (a fixed frame). */
      contain: boolean
      maxHeight: number | null
      /** The box fills its column's width, `ratio` held until `maxHeight` (the preset's `fill`). */
      fill: boolean
      /** The cap as CSS, in place of `maxHeight` where the box sits (the editor's `EDITOR_CAP`). */
      cap?: string
    }
  | {
      mode: "grid"
      ratio: number
      /** Track sizes in fr. */
      columns: number[]
      rows: number[]
      tiles: LayoutTile[]
      /** Items past the last tile, counted on it as "+N". */
      more: number
      maxHeight: number | null
      cap?: string
    }
  | {
      mode: "strip"
      /** Each item's width / height at the strip's row height. */
      widths: number[]
      height: number
      phoneHeight: number
      cap?: string
    }
  | {
      mode: "frame"
      ratio: number
      contain: boolean
      maxHeight: number | null
      fill: boolean
      cap?: string
    }

export interface LayoutOptions {
  /** The gallery edits its items: nothing may hide behind "+N" or a swipe. */
  editable?: boolean
  density?: MediaDensity
  /** A network's own crop range for its frame (an Instagram post type's `image_aspect`). */
  frameRange?: readonly number[] | null
}

function capFor(preset: MediaPreset, density: MediaDensity): number | null {
  const own = preset.single.maxHeight
  if (density === "full") return own
  if (density === "editor") return own == null ? EDITOR_MAX_HEIGHT : Math.min(own, EDITOR_MAX_HEIGHT)
  const card = preset.cardMaxHeight ?? CARD_MAX_HEIGHT
  return own == null ? card : Math.min(own, card)
}

const tile = (index: number, col: number, row: number, colSpan = 1, rowSpan = 1): LayoutTile =>
  ({ index, col, row, colSpan, rowSpan })

function mosaic(preset: MediaPreset, count: number): Omit<Extract<MediaLayout, { mode: "grid" }>, "more" | "maxHeight"> {
  const shown = Math.min(count, 4)
  const ratio = preset.mosaic[shown - 2]
  if (shown === 2) return { mode: "grid", ratio, columns: [1, 1], rows: [1], tiles: [tile(0, 1, 1), tile(1, 2, 1)] }
  if (shown === 3) {
    return { mode: "grid", ratio, columns: [1, 1], rows: [1, 1], tiles: [tile(0, 1, 1, 1, 2), tile(1, 2, 1), tile(2, 2, 2)] }
  }
  return {
    mode: "grid", ratio, columns: [1, 1], rows: [1, 1],
    tiles: [tile(0, 1, 1), tile(1, 2, 1), tile(2, 1, 2), tile(3, 2, 2)],
  }
}

/** LinkedIn's and Facebook's: no taller than 4:5. */
const HERO_MIN_RATIO = 4 / 5
/** At least this wide (width / height), the first item leads on top; narrower, on the left. */
const HERO_WIDE = 4 / 3

/**
 * Two items split the box (stacked when the first is wide, else side by side);
 * three and more put the first as a hero, on top when it is wide, on the left
 * otherwise, the next ones as square-ish tiles beside it.
 */
function hero(ratios: number[], shown: number): Omit<Extract<MediaLayout, { mode: "grid" }>, "more" | "maxHeight"> {
  const first = ratios[0]
  const wide = first >= HERO_WIDE
  if (shown === 2) {
    if (wide) {
      const each = clampRatio(first, HERO_WIDE, 2)
      return {
        mode: "grid", ratio: Math.max(each / 2, HERO_MIN_RATIO), columns: [1], rows: [1, 1],
        tiles: [tile(0, 1, 1), tile(1, 1, 2)],
      }
    }
    const widths = ratios.slice(0, 2).map((r) => clampRatio(r, 2 / 3, 1))
    return {
      mode: "grid", ratio: widths[0] + widths[1], columns: widths, rows: [1],
      tiles: [tile(0, 1, 1), tile(1, 2, 1)],
    }
  }
  const rest = shown - 1
  if (wide) {
    const heroHeight = 1 / clampRatio(first, HERO_WIDE, 2)
    const restHeight = 1 / rest
    return {
      mode: "grid", ratio: Math.max(1 / (heroHeight + restHeight), HERO_MIN_RATIO),
      columns: Array.from({ length: rest }, () => 1), rows: [heroHeight, restHeight],
      tiles: [tile(0, 1, 1, rest), ...Array.from({ length: rest }, (_, i) => tile(i + 1, i + 1, 2))],
    }
  }
  const height = (2 / 3) / clampRatio(first, 2 / 3, 1)
  return {
    mode: "grid", ratio: Math.max(1 / height, HERO_MIN_RATIO),
    columns: [2, 1], rows: Array.from({ length: rest }, () => 1),
    tiles: [tile(0, 1, 1, 1, rest), ...Array.from({ length: rest }, (_, i) => tile(i + 1, 2, i + 1))],
  }
}

/** Facebook's five: two square-ish on top, three below (six columns, rows 3 : 2). */
function facebookFive(): Omit<Extract<MediaLayout, { mode: "grid" }>, "more" | "maxHeight"> {
  return {
    mode: "grid", ratio: 1.2, columns: [1, 1, 1, 1, 1, 1], rows: [3, 2],
    tiles: [tile(0, 1, 1, 3), tile(1, 4, 1, 3), tile(2, 1, 2, 2), tile(3, 3, 2, 2), tile(4, 5, 2, 2)],
  }
}

function strip(preset: MediaPreset, ratios: number[]): MediaLayout {
  const { height, phoneHeight, min, max } = preset.strip
  return { mode: "strip", widths: ratios.map((r) => clampRatio(r, min, max)), height, phoneHeight }
}

/**
 * The layout of items whose shapes (width / height; a placeholder where
 * unknown) are `ratios`, under `preset`. Null for no items.
 */
export function layoutMedia(preset: MediaPreset, ratios: readonly number[], options: LayoutOptions = {}): MediaLayout | null {
  const { editable = false, density = "card", frameRange } = options
  const count = ratios.length
  if (count === 0) return null
  const list = ratios.map((r) => (Number.isFinite(r) && r > 0 ? r : 1))
  const maxHeight = capFor(preset, density)
  // The editor draws the frame at its shape beside the text (TikTok's 9:16), never a column-wide letterbox.
  const fill = !!preset.fill && density !== "editor"
  const cap = density === "editor" ? { cap: EDITOR_CAP } : {}

  if (count === 1) {
    // The editor shows the attachment itself, small and at its own shape (no
    // network frame, crop or blurred letterbox): the preview pane shows the network's look.
    if (density === "editor") {
      const ratio = clampRatio(list[0], 1 / 2, 2)
      return { mode: "single", ratio, cropped: Math.abs(ratio - list[0]) > 0.005, contain: false, maxHeight, fill: false, ...cap }
    }
    if (preset.frame) return { mode: "single", ratio: preset.frame, cropped: false, contain: true, maxHeight, fill, ...cap }
    const [min, max] = frameRange && frameRange.length === 2 ? frameRange : [preset.single.min, preset.single.max]
    const ratio = clampRatio(list[0], min, max)
    return { mode: "single", ratio, cropped: Math.abs(ratio - list[0]) > 0.005, contain: false, maxHeight, fill, ...cap }
  }

  if (preset.multi === "strip") return { ...strip(preset, list), ...cap }
  if (preset.multi === "frame") {
    if (editable) return { ...strip(preset, list), ...cap }
    const [min, max] = frameRange && frameRange.length === 2 ? frameRange : [preset.single.min, preset.single.max]
    return preset.frame
      ? { mode: "frame", ratio: preset.frame, contain: true, maxHeight, fill, ...cap }
      : { mode: "frame", ratio: clampRatio(list[0], min, max), contain: false, maxHeight, fill, ...cap }
  }
  if ((editable || preset.stripPastMax) && count > preset.maxTiles) return { ...strip(preset, list), ...cap }

  const shown = Math.min(count, preset.maxTiles)
  const more = count - shown
  if (preset.multi === "mosaic") return { ...mosaic(preset, count), more, maxHeight, ...cap }
  if (preset.multi === "facebook" && shown === 5) return { ...facebookFive(), more, maxHeight, ...cap }
  return { ...hero(list, shown), more, maxHeight, ...cap }
}

/** "0:08", "1:02:05": a video's length on its tile. */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, "0")
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`
}

/** A box `ratio` wide that fills its column, no taller than `maxHeight` (or the CSS `cap`): its CSS width. */
export function boxWidth(ratio: number, maxHeight: number | null, cap?: string): string {
  if (cap) return `min(100%, calc(${Number(ratio.toFixed(4))} * ${cap}))`
  return maxHeight == null ? "100%" : `min(100%, ${Math.round(maxHeight * ratio)}px)`
}

/**
 * A single box's or a frame's size: at its shape, no wider than its column and
 * no taller than its cap; a `fill` box always the column's width, at its shape
 * until the cap, past it the cap's height (the item whole over its blur).
 */
export function boxStyle(layout: { ratio: number; maxHeight: number | null; fill: boolean; cap?: string }): CSSProperties {
  if (!layout.fill) return { aspectRatio: String(layout.ratio), width: boxWidth(layout.ratio, layout.maxHeight, layout.cap) }
  return { aspectRatio: String(layout.ratio), width: "100%", maxHeight: layout.cap ?? layout.maxHeight ?? undefined }
}

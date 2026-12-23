/**
 * Where a picture stands on its background, in the pixels of the file the server will draw.
 *
 * The twin of `back/app/services/backdrops/geometry.py`: both are tested against one file of cases
 * (`back/tests/fixtures/backdrop_geometry.json`), so the preview never shows what the file will not be.
 */

export type BackdropShape = "auto" | "background" | "1:1" | "4:5" | "16:9" | "9:16"
export type BackdropShadow = "none" | "soft" | "strong"

export const BACKDROP_SHAPES: readonly BackdropShape[] = ["auto", "background", "1:1", "4:5", "16:9", "9:16"]
export const BACKDROP_SHADOWS: readonly BackdropShadow[] = ["none", "soft", "strong"]
/** The most a margin takes (percent of the result's short side) and a corner rounds (percent of the picture's). */
export const PADDING_MAX = 30
export const CORNERS_MAX = 50

export interface BackdropSettings {
  shape: BackdropShape
  padding: number
  corners: number
  shadow: BackdropShadow
}

/** The server's own defaults (`BackdropRequest`). */
export const BACKDROP_DEFAULTS: BackdropSettings = { shape: "auto", padding: 8, corners: 4, shadow: "soft" }

const MAX_SIDE = 4096
const GOOD_SHORT_SIDE = 1080
const MAX_ENLARGE = 2
const SHADOW_ROOM = 0.08
/** How far the shadow falls, how soft its edge is (standard deviation), how dark it is: shares of the room beside the picture. */
const SHADOW_LOOK: Record<BackdropShadow, readonly [number, number, number]> = {
  none: [0, 0, 0], soft: [0.25, 0.3, 0.32], strong: [0.35, 0.42, 0.55],
}
/** The shadow's colour (`render.py`), without its alpha. */
export const SHADOW_RGB = "10 8 30"

export interface BackdropLayout {
  width: number
  height: number
  x: number
  y: number
  photoWidth: number
  photoHeight: number
  radius: number
  shadowDrop: number
  shadowBlur: number
  shadowAlpha: number
}

type Size = readonly [width: number, height: number]

/** Half up, as Python's twin; `Math.round` does the same for the positive numbers here. */
const round = (value: number) => Math.floor(value + 0.5)

export function backdropLayout(photo: Size, background: Size, { shape, padding, corners, shadow }: BackdropSettings): BackdropLayout {
  const [width, height] = photo
  const margin = padding / 100
  let fullWidth: number
  let fullHeight: number
  if (shape === "auto") {
    const side = (margin * Math.min(width, height)) / (1 - 2 * margin)
    fullWidth = width + 2 * side
    fullHeight = height + 2 * side
  } else {
    let ratio: number
    if (shape === "background") ratio = background[0] / background[1]
    else {
      const [across, down] = shape.split(":").map(Number)
      ratio = across / down
    }
    // The smallest canvas of this ratio that holds the picture with the margin on every side.
    const wide = Math.max(ratio, 1)
    const tall = Math.max(1 / ratio, 1)
    const short = Math.max(width / (wide - 2 * margin), height / (tall - 2 * margin))
    fullWidth = short * wide
    fullHeight = short * tall
  }
  const longest = Math.max(fullWidth, fullHeight)
  const scale = Math.min(MAX_SIDE / longest, Math.max(1, Math.min(MAX_ENLARGE, GOOD_SHORT_SIDE / Math.min(fullWidth, fullHeight))))
  const canvasWidth = Math.max(1, round(fullWidth * scale))
  const canvasHeight = Math.max(1, round(fullHeight * scale))
  const photoWidth = Math.min(canvasWidth, Math.max(1, round(width * scale)))
  const photoHeight = Math.min(canvasHeight, Math.max(1, round(height * scale)))
  const room = Math.min(margin, SHADOW_ROOM) * Math.min(canvasWidth, canvasHeight)
  const [drop, blur, alpha] = SHADOW_LOOK[shadow]
  return {
    width: canvasWidth,
    height: canvasHeight,
    x: Math.floor((canvasWidth - photoWidth) / 2),
    y: Math.floor((canvasHeight - photoHeight) / 2),
    photoWidth,
    photoHeight,
    radius: round((corners / 100) * Math.min(photoWidth, photoHeight)),
    shadowDrop: drop * room,
    shadowBlur: blur * room,
    shadowAlpha: room ? alpha : 0,
  }
}

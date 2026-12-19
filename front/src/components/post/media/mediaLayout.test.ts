import { describe, expect, it } from "vitest"
import {
  CARD_MAX_HEIGHT,
  MEDIA_PRESETS,
  boxStyle,
  boxWidth,
  clampRatio,
  formatDuration,
  isYouTubeShort,
  layoutMedia,
  placeholderRatio,
  presetFor,
  type MediaLayout,
  type MediaPresetId,
} from "./mediaLayout"

const PRESETS = Object.keys(MEDIA_PRESETS) as MediaPresetId[]
const COUNTS = [1, 2, 3, 4, 5, 6, 10, 20]
const SHAPES: Record<string, number> = { portrait916: 9 / 16, portrait34: 3 / 4, square: 1, landscape169: 16 / 9, panorama31: 3 }

type Grid = Extract<MediaLayout, { mode: "grid" }>

/** Every cell of the grid is covered by exactly one tile: nothing ragged, no hole. */
function expectFullyCovered(grid: Grid) {
  const cells = new Map<string, number>()
  for (const t of grid.tiles) {
    expect(t.col + t.colSpan - 1).toBeLessThanOrEqual(grid.columns.length)
    expect(t.row + t.rowSpan - 1).toBeLessThanOrEqual(grid.rows.length)
    for (let c = t.col; c < t.col + t.colSpan; c++) {
      for (let r = t.row; r < t.row + t.rowSpan; r++) cells.set(`${c}:${r}`, (cells.get(`${c}:${r}`) ?? 0) + 1)
    }
  }
  expect(cells.size).toBe(grid.columns.length * grid.rows.length)
  for (const n of cells.values()) expect(n).toBe(1)
}

describe("layoutMedia: every preset × count × shape × editable", () => {
  for (const id of PRESETS) {
    const preset = MEDIA_PRESETS[id]
    for (const count of COUNTS) {
      for (const [shapeName, shape] of Object.entries(SHAPES)) {
        for (const editable of [false, true]) {
          it(`${id} · ${count} · ${shapeName} · ${editable ? "editable" : "read-only"}`, () => {
            const layout = layoutMedia(preset, Array.from({ length: count }, () => shape), { editable })!
            expect(layout).not.toBeNull()
            if (count === 1) {
              expect(layout.mode).toBe("single")
              if (layout.mode !== "single") return
              expect(layout.ratio).toBeGreaterThanOrEqual(preset.single.min - 1e-9)
              expect(layout.ratio).toBeLessThanOrEqual(preset.single.max + 1e-9)
              if (!preset.frame) expect(layout.cropped).toBe(shape < preset.single.min || shape > preset.single.max)
              return
            }
            if (layout.mode === "grid") {
              expect(layout.tiles).toHaveLength(Math.min(count, preset.maxTiles))
              expect(layout.more).toBe(count - layout.tiles.length)
              expect(layout.tiles.map((t) => t.index)).toEqual(layout.tiles.map((_, i) => i))
              expectFullyCovered(layout)
              expect(layout.ratio).toBeGreaterThan(0)
              if (preset.multi === "hero" || preset.multi === "facebook") expect(layout.ratio).toBeGreaterThanOrEqual(4 / 5)
              // Editing hides nothing behind "+N".
              if (editable) expect(layout.more).toBe(0)
            } else if (layout.mode === "strip") {
              expect(layout.widths).toHaveLength(count)
              for (const w of layout.widths) {
                expect(w).toBeGreaterThanOrEqual(preset.strip.min)
                expect(w).toBeLessThanOrEqual(preset.strip.max)
              }
            } else if (layout.mode === "frame") {
              expect(editable).toBe(false)
            }
            if (editable) expect(layout.mode).not.toBe("frame")
          })
        }
      }
    }
  }
})

describe("layoutMedia: the networks' shapes", () => {
  it("X: one photo at its shape inside 3:4–2:1, a 9:16 photo cropped to 3:4", () => {
    const x = MEDIA_PRESETS.x
    expect(layoutMedia(x, [16 / 9])).toMatchObject({ mode: "single", ratio: 16 / 9, cropped: false })
    expect(layoutMedia(x, [9 / 16])).toMatchObject({ mode: "single", ratio: 3 / 4, cropped: true })
    expect(layoutMedia(x, [3])).toMatchObject({ mode: "single", ratio: 2, cropped: true })
  })

  it("X: a 16:9 mosaic — halves, a tall tile and two stacked, 2×2, then +N", () => {
    const x = MEDIA_PRESETS.x
    expect(layoutMedia(x, [1, 1])).toMatchObject({ mode: "grid", ratio: 16 / 9, columns: [1, 1], rows: [1] })
    const three = layoutMedia(x, [1, 1, 1]) as Grid
    expect(three.tiles[0]).toMatchObject({ col: 1, row: 1, rowSpan: 2 })
    expect(layoutMedia(x, [1, 1, 1, 1])).toMatchObject({ columns: [1, 1], rows: [1, 1], more: 0 })
    // Past four X swipes: every photo is in the strip, none behind "+N".
    const many = layoutMedia(x, [4 / 3, 1 / 3, ...Array(18).fill(1)])
    expect(many).toMatchObject({ mode: "strip" })
    if (many?.mode === "strip") {
      expect(many.widths).toHaveLength(20)
      expect(many.widths.slice(0, 3)).toEqual([1.18, 9 / 16, 1])
    }
  })

  it("Bluesky: 2:1 for two and three, 3:2 for four", () => {
    const b = MEDIA_PRESETS.bluesky
    expect((layoutMedia(b, [1, 1]) as Grid).ratio).toBe(2)
    expect((layoutMedia(b, [1, 1, 1]) as Grid).ratio).toBe(2)
    expect((layoutMedia(b, [1, 1, 1, 1]) as Grid).ratio).toBe(3 / 2)
  })

  it("Threads: a strip of every item, read-only too; 12 photos are 12 tiles", () => {
    const layout = layoutMedia(MEDIA_PRESETS.threads, Array(12).fill(9 / 16))
    expect(layout).toMatchObject({ mode: "strip", height: 260, phoneHeight: 200 })
    expect((layout as Extract<MediaLayout, { mode: "strip" }>).widths).toEqual(Array(12).fill(3 / 4))
  })

  it("LinkedIn: a wide first item leads on top, a tall one on the left", () => {
    const li = MEDIA_PRESETS.linkedin
    const top = layoutMedia(li, [16 / 9, 1, 1, 1]) as Grid
    expect(top.tiles[0]).toMatchObject({ col: 1, row: 1, colSpan: 3, rowSpan: 1 })
    const left = layoutMedia(li, [3 / 4, 1, 1, 1]) as Grid
    expect(left.tiles[0]).toMatchObject({ col: 1, row: 1, colSpan: 1, rowSpan: 3 })
    expect(layoutMedia(li, Array(7).fill(1))).toMatchObject({ more: 3 })
  })

  it("Facebook: five as two over three; more counted on the fifth", () => {
    const fb = MEDIA_PRESETS.facebook
    const five = layoutMedia(fb, Array(5).fill(1)) as Grid
    expect(five).toMatchObject({ columns: [1, 1, 1, 1, 1, 1], rows: [3, 2], more: 0 })
    expect(layoutMedia(fb, Array(8).fill(1))).toMatchObject({ more: 3 })
    // Two wide photos stack, two tall ones sit side by side.
    expect(layoutMedia(fb, [16 / 9, 16 / 9])).toMatchObject({ columns: [1], rows: [1, 1] })
    expect(layoutMedia(fb, [3 / 4, 3 / 4])).toMatchObject({ columns: [3 / 4, 3 / 4], rows: [1], ratio: 1.5 })
  })

  it("TikTok: one 9:16 frame, the item contained; a photo set swipes in it", () => {
    const tt = MEDIA_PRESETS.tiktok
    expect(layoutMedia(tt, [16 / 9])).toMatchObject({ mode: "single", ratio: 9 / 16, contain: true, cropped: false })
    expect(layoutMedia(tt, [1, 1, 1])).toMatchObject({ mode: "frame", ratio: 9 / 16, contain: true })
  })

  it("TikTok fills its column (a card to 560px tall); the other networks keep their own width", () => {
    const tt = MEDIA_PRESETS.tiktok
    expect(layoutMedia(tt, [9 / 16])).toMatchObject({ fill: true, maxHeight: 560 })
    expect(layoutMedia(tt, [1, 1])).toMatchObject({ mode: "frame", fill: true, maxHeight: 560 })
    expect(layoutMedia(tt, [9 / 16], { density: "full" })).toMatchObject({ fill: true, maxHeight: null })
    // The composer's editor: the item at its own shape under the cap, never a column-wide letterbox or the network's frame.
    expect(layoutMedia(tt, [9 / 16], { density: "editor" })).toMatchObject({ mode: "single", ratio: 9 / 16, fill: false })
    expect(layoutMedia(tt, [16 / 9], { density: "editor" })).toMatchObject({ mode: "single", ratio: 16 / 9, contain: false, fill: false })
    expect(layoutMedia(MEDIA_PRESETS.x, [9 / 16])).toMatchObject({ fill: false, maxHeight: CARD_MAX_HEIGHT })
    expect(boxStyle({ ratio: 9 / 16, maxHeight: 560, fill: true })).toEqual({ aspectRatio: String(9 / 16), width: "100%", maxHeight: 560 })
    expect(boxStyle({ ratio: 3 / 4, maxHeight: 420, fill: false })).toEqual({ aspectRatio: String(3 / 4), width: "min(100%, 315px)" })
  })

  it("Instagram: the frame takes the first slide's shape, held in the post type's range", () => {
    const ig = MEDIA_PRESETS.instagram
    expect(layoutMedia(ig, [9 / 16, 1], { frameRange: [0.8, 1.91] })).toMatchObject({ mode: "frame", ratio: 0.8 })
    expect(layoutMedia(ig, [1, 9 / 16])).toMatchObject({ mode: "frame", ratio: 1 })
  })

  it("an edited gallery past the grid is a strip; within it, the same grid", () => {
    const x = MEDIA_PRESETS.x
    expect(layoutMedia(x, Array(4).fill(1), { editable: true })).toMatchObject({ mode: "grid" })
    expect(layoutMedia(x, Array(5).fill(1), { editable: true })).toMatchObject({ mode: "strip" })
    expect(layoutMedia(MEDIA_PRESETS.instagram, [1, 1], { editable: true })).toMatchObject({ mode: "strip" })
  })

  it("a card caps the box at 420px; a full preview at the network's own cap", () => {
    expect(layoutMedia(MEDIA_PRESETS.x, [1])).toMatchObject({ maxHeight: CARD_MAX_HEIGHT })
    expect(layoutMedia(MEDIA_PRESETS.x, [1], { density: "full" })).toMatchObject({ maxHeight: 510 })
    expect(layoutMedia(MEDIA_PRESETS.linkedin, [1], { density: "full" })).toMatchObject({ maxHeight: null })
    expect(layoutMedia(MEDIA_PRESETS.linkedin, [1])).toMatchObject({ maxHeight: CARD_MAX_HEIGHT })
  })

  it("no items, no layout; a bad ratio reads as square", () => {
    expect(layoutMedia(MEDIA_PRESETS.x, [])).toBeNull()
    expect(layoutMedia(MEDIA_PRESETS.x, [Number.NaN])).toMatchObject({ ratio: 1 })
  })
})

describe("helpers", () => {
  it("presetFor: a known network's own, anything else X's", () => {
    expect(presetFor("threads").id).toBe("threads")
    expect(presetFor(null).id).toBe("x")
    expect(layoutMedia(presetFor(null), Array(6).fill(1))).toMatchObject({ mode: "grid", more: 2 })
    expect(presetFor("mastodon").id).toBe("mastodon")
    expect(presetFor("myspace").id).toBe("x")
    expect(presetFor("youtube").id).toBe("youtube")
  })

  it("youtube: one video sits whole in the 16:9 player, a vertical one on its sides", () => {
    expect(layoutMedia(MEDIA_PRESETS.youtube, [9 / 16], { density: "full" })).toMatchObject({ mode: "single", ratio: 16 / 9, contain: true })
    expect(layoutMedia(MEDIA_PRESETS.youtube, [16 / 9, 1], { density: "full" })).toMatchObject({ mode: "frame", ratio: 16 / 9 })
  })

  it("isYouTubeShort: vertical or square and known to be at most three minutes", () => {
    const vertical = { width: 1080, height: 1920 }
    expect(isYouTubeShort(vertical, 59)).toBe(true)
    expect(isYouTubeShort(vertical, 180)).toBe(true)
    expect(isYouTubeShort({ width: 1080, height: 1080 }, 120)).toBe(true)
    expect(isYouTubeShort(vertical, 300)).toBe(false)
    expect(isYouTubeShort({ width: 1920, height: 1080 }, 30)).toBe(false)
    expect(isYouTubeShort(vertical, undefined)).toBe(false)
    expect(isYouTubeShort(null, 30)).toBe(false)
  })

  it("clampRatio, placeholderRatio, boxWidth, formatDuration", () => {
    expect(clampRatio(0.2, 0.5, 2)).toBe(0.5)
    expect(clampRatio(3, 0.5, 2)).toBe(2)
    expect(placeholderRatio("image")).toBe(1)
    expect(placeholderRatio("video")).toBe(16 / 9)
    expect(boxWidth(0.75, 420)).toBe("min(100%, 315px)")
    expect(boxWidth(1, null)).toBe("100%")
    expect(formatDuration(8)).toBe("0:08")
    expect(formatDuration(3725)).toBe("1:02:05")
  })
})

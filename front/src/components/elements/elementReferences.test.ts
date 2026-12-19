import { describe, expect, it } from "vitest"

import type { ElementFile, Element } from "@/types/elements"

import { elementImagesIn, elementPreviews, elementTiles, elementVideosOf, referenceCount } from "./elementReferences"

const image = (n: number, available = true): ElementFile => ({
  assetId: `a${n}`, url: available ? `https://cdn.test/a${n}.png` : null, width: 1, height: 1, altText: null, available,
})
const item = (slug: string, images: ElementFile[]): Element => ({
  id: slug, slug, name: slug, category: "prop", text: "", images, order: 0, lastUsedAt: null, createdAt: "", updatedAt: "", voice: null, locations: [], props: [], characters: [],
})
const ITEMS = [item("logo", [image(1), image(2)]), item("team", [image(2), image(3, false)])]
/** A voice's sample: an audio, never a picture. */
const VOICE = { ...item("maya-voice", [{ ...image(5), url: "https://cdn.test/a5.mp3", mediaType: "audio" as const, durationSeconds: 6 }]), category: "voice" as const }

describe("elementImagesIn", () => {
  it("each available file of the named items once", () => {
    expect(elementImagesIn("@logo and @team, $50", ITEMS).map((i) => i.assetId)).toEqual(["a1", "a2"])
    expect(elementImagesIn("logo", ITEMS)).toEqual([])
    expect(elementImagesIn(null, ITEMS)).toEqual([])
  })
  it("a voice's sample is no picture", () => {
    expect(elementImagesIn("@logo @maya-voice", [...ITEMS, VOICE]).map((i) => i.assetId)).toEqual(["a1", "a2"])
  })
})

describe("referenceCount", () => {
  const two = [image(1), image(2)]
  it("the request's own photos, then the pictures that are none of them", () => {
    expect(referenceCount([], two)).toBe(2)
    expect(referenceCount([{ kind: "chat_photo", url: "https://cdn.test/mine.png" }], two)).toBe(3)
    expect(referenceCount([{ kind: "chat_photo", url: "https://cdn.test/a1.png" }], two)).toBe(2)
    expect(referenceCount([{ kind: "chat_photo", url: "https://cdn.test/a1.png.chat-safe-9f" }], two)).toBe(2)
  })
  it("a photo whose file is not known may be one of them: never counted over", () => {
    expect(referenceCount([{ kind: "chat_photo", url: null }], two)).toBe(2)
    expect(referenceCount([{ kind: "post_media", url: "https://cdn.test/post.png" }], two)).toBe(2)
    expect(referenceCount([{ kind: "chat_photo" }, { kind: "chat_photo" }, { kind: "chat_photo" }], two)).toBe(3)
  })
})

describe("elementPreviews", () => {
  it("the items' available pictures, none already sent as a photo", () => {
    expect(elementPreviews(ITEMS, [{ id: "p", url: "https://cdn.test/a1.png" }])).toEqual([
      { id: "a2", url: "https://cdn.test/a2.png", element: { slug: "logo", name: "logo" }, preview: true },
    ])
  })
  it("a voice's sample as an audio, never an image", () => {
    expect(elementPreviews([VOICE])).toEqual([
      { id: "a5", url: "https://cdn.test/a5.mp3", element: { slug: "maya-voice", name: "maya-voice" }, preview: true, audio: true, seconds: 6 },
    ])
  })
})

describe("elementVideosOf", () => {
  it("each live video of the items once, never a picture or a gone file", () => {
    const video = (n: number, available = true): ElementFile => ({ ...image(n, available), mediaType: "video" })
    const items = [item("promo", [video(7), image(1)]), item("cup", [video(7), video(8), video(9, false)])]
    expect(elementVideosOf(items)).toEqual(["a7", "a8"])
    expect(elementVideosOf(ITEMS)).toEqual([])
  })
})

describe("elementTiles", () => {
  it("each live file of the named items once, in their order, marked as the item's", () => {
    const tiles = elementTiles(ITEMS)
    expect(tiles.map((t) => t.key)).toEqual(["element:logo:a1", "element:logo:a2"])
    expect(tiles[0]).toMatchObject({ previewUrl: "https://cdn.test/a1.png", status: "ready", element: { slug: "logo", name: "logo" } })
    expect(elementTiles([])).toEqual([])
  })

  it("none the strip already holds, a video as a video", () => {
    const attached = [{ key: "k", name: "", previewUrl: "https://cdn.test/a1.png", status: "ready" as const, progress: 100 }]
    expect(elementTiles(ITEMS, attached).map((t) => t.key)).toEqual(["element:logo:a2"])
    const clip = item("clip", [{ ...image(9), mediaType: "video" }])
    expect(elementTiles([clip])[0].video).toBe(true)
    expect(elementTiles([VOICE])[0]).toMatchObject({ audio: true, durationSeconds: 6, previewUrl: "https://cdn.test/a5.mp3" })
    expect(elementTiles([VOICE])[0].video).toBeUndefined()
  })
})

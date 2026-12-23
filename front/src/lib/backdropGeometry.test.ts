import { readFileSync } from "node:fs"
import { resolve } from "node:path"
import { describe, expect, it } from "vitest"

import { backdropLayout, type BackdropSettings } from "./backdropGeometry"

interface Case {
  name: string
  photo: [number, number]
  background: [number, number]
  settings: BackdropSettings
  layout: Record<string, number>
}

/** The same cases the server's renderer is tested on: the preview and the file never part. */
const CASES = JSON.parse(
  readFileSync(resolve(process.cwd(), "../back/tests/fixtures/backdrop_geometry.json"), "utf8"),
) as Case[]

describe("backdropLayout", () => {
  it.each(CASES.map((one) => [one.name, one] as const))("%s", (_name, one) => {
    const got = backdropLayout(one.photo, one.background, one.settings)
    const expected = one.layout
    expect([got.width, got.height, got.x, got.y, got.photoWidth, got.photoHeight, got.radius]).toEqual(
      [expected.width, expected.height, expected.x, expected.y, expected.photo_width, expected.photo_height, expected.radius],
    )
    expect(got.shadowDrop).toBeCloseTo(expected.shadow_drop, 3)
    expect(got.shadowBlur).toBeCloseTo(expected.shadow_blur, 3)
    expect(got.shadowAlpha).toBeCloseTo(expected.shadow_alpha, 6)
  })
})

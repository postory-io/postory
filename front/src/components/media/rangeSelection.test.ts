import { describe, expect, it } from "vitest"

import { anchorAt, keepAnchor, NO_ANCHOR, selectRange } from "./rangeSelection"

const tiles = ["a", "b", "c", "d", "e", "f"].map((id) => ({ id }))
const [a, b, c, d, e, f] = tiles
const ids = (items: { id: string }[]) => items.map(({ id }) => id)

describe("selectRange", () => {
  it("selects every tile from the anchor to the target, inclusive, forward", () => {
    const ranged = selectRange(tiles, [b], anchorAt("b"), e)
    expect(ids(ranged.selected)).toEqual(["b", "c", "d", "e"])
    expect(ranged.anchor).toEqual({ id: "b", added: ["c", "d", "e"] })
  })

  it("selects backward in grid order", () => {
    const ranged = selectRange(tiles, [e], anchorAt("e"), b)
    expect(ids(ranged.selected)).toEqual(["e", "b", "c", "d"])
    expect(ranged.anchor.id).toBe("e")
  })

  it("re-ranges from the same anchor: the last range is replaced, picks outside it stay", () => {
    const first = selectRange(tiles, [f, b], anchorAt("b"), e)
    expect(ids(first.selected)).toEqual(["f", "b", "c", "d", "e"])
    const second = selectRange(tiles, first.selected, first.anchor, c)
    expect(ids(second.selected)).toEqual(["f", "b", "c"])
    const backward = selectRange(tiles, second.selected, second.anchor, a)
    expect(ids(backward.selected)).toEqual(["f", "b", "a"])
  })

  it("a tile picked before the range stays when a re-range no longer covers it", () => {
    const first = selectRange(tiles, [b, d], anchorAt("b"), e)
    expect(first.anchor.added).toEqual(["c", "e"])
    expect(ids(selectRange(tiles, first.selected, first.anchor, c).selected)).toEqual(["b", "d", "c"])
  })

  it("a Cmd toggle keeps the anchor and takes its tile out of the range", () => {
    const first = selectRange(tiles, [b], anchorAt("b"), e)
    const toggled = first.selected.filter(({ id }) => id !== "d")
    const anchor = keepAnchor(first.anchor, "d")
    expect(anchor).toEqual({ id: "b", added: ["c", "e"] })
    // Ranging again covers d again, the way a range does.
    expect(ids(selectRange(tiles, toggled, anchor, f).selected)).toEqual(["b", "c", "d", "e", "f"])
    expect(keepAnchor(NO_ANCHOR, "c")).toEqual(anchorAt("c"))
  })

  it("with no anchor in view, selects the target alone and makes it the anchor", () => {
    const none = selectRange(tiles, [], NO_ANCHOR, c)
    expect(ids(none.selected)).toEqual(["c"])
    expect(none.anchor).toEqual(anchorAt("c"))
    const gone = selectRange(tiles, [{ id: "z" }], { id: "z", added: ["y"] }, d)
    expect(ids(gone.selected)).toEqual(["z", "d"])
    expect(gone.anchor).toEqual(anchorAt("d"))
  })

  it("adds what the picker admits and names each refusal, the rest of the range still tried", () => {
    const admit = (picked: { id: string }[], next: { id: string }) =>
      next.id === "c" ? "rule" : picked.length >= 3 ? "room" : null
    const ranged = selectRange(tiles, [a], anchorAt("a"), f, admit)
    expect(ids(ranged.selected)).toEqual(["a", "b", "d"])
    expect(ranged.refused).toEqual(["rule", "room", "room"])
    expect(ranged.anchor.added).toEqual(["b", "d"])
  })
})

/**
 * Shift-click range selection the file-manager way (Finder, Google Photos):
 * a plain click or tick sets the anchor; Shift+click selects every tile from
 * the anchor to the clicked one, in the order the grid shows (sort and filters
 * applied), either direction. A second Shift+click from the same anchor
 * replaces what the last range added and keeps what was selected outside it.
 * Only loaded tiles are in the grid's order, so a range never reaches past them.
 */
export interface RangeAnchor {
  /** The tile the next Shift+click ranges from; null: none yet. */
  id: string | null
  /** What the last range added: the next range from this anchor replaces it. */
  added: string[]
}

export const NO_ANCHOR: RangeAnchor = { id: null, added: [] }

/** A plain click or tick: the new anchor, no range yet. */
export function anchorAt(id: string): RangeAnchor {
  return { id, added: [] }
}

/** A Cmd/Ctrl toggle keeps the anchor (or sets one); the toggled tile is the user's own pick now, outside the range. */
export function keepAnchor(anchor: RangeAnchor, id: string): RangeAnchor {
  return anchor.id === null ? anchorAt(id) : { id: anchor.id, added: anchor.added.filter((added) => added !== id) }
}

export interface RangeResult<T, R> {
  selected: T[]
  anchor: RangeAnchor
  /** Why each tile of the range left out was refused, in grid order. */
  refused: R[]
}

/**
 * Shift+click on `target`: the selection with the range from the anchor to it.
 * New tiles join in grid order after what stays selected; `admit` may refuse
 * one (a picker's room or media rules), and the rest of the range still tries.
 * With no anchor in view (another folder, a file gone) it selects the target
 * alone and makes it the anchor.
 */
export function selectRange<T extends { id: string }, R = never>(
  visible: T[],
  selected: T[],
  anchor: RangeAnchor,
  target: T,
  admit?: (picked: T[], next: T) => R | null,
): RangeResult<T, R> {
  const from = anchor.id === null ? -1 : visible.findIndex(({ id }) => id === anchor.id)
  const to = visible.findIndex(({ id }) => id === target.id)
  const span = from < 0 || to < 0 ? [target] : visible.slice(Math.min(from, to), Math.max(from, to) + 1)
  const replaced = new Set(from < 0 ? [] : anchor.added)
  const kept = selected.filter(({ id }) => !replaced.has(id))
  const keptIds = new Set(kept.map(({ id }) => id))
  const picked = [...kept]
  const added: string[] = []
  const refused: R[] = []
  for (const item of span) {
    if (keptIds.has(item.id)) continue
    const refusal = admit ? admit(picked, item) : null
    if (refusal !== null) {
      refused.push(refusal)
      continue
    }
    picked.push(item)
    added.push(item.id)
  }
  return { selected: picked, anchor: from < 0 ? anchorAt(target.id) : { id: anchor.id, added }, refused }
}

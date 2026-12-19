// Which optional dropdowns appear for each mode.
// "mode" is always shown inline. Dropdowns in `inline` appear in the dropdown bar.
// Dropdowns in `drawer` go to MoreDrawer. Adding a dropdown is a one-line change.

export type DropdownId =
  | "post-type"
  | "length"
  | "language"

export const MODE_DROPDOWNS: Record<string, { inline: DropdownId[]; drawer: DropdownId[] }> = {
  auto:        { inline: ["post-type", "length", "language"], drawer: [] },
  // "format" is no longer a session mode: a post's Format button and the
  // /fix-format skill format in the chat.
}

export function getDropdownVisibility(modeSlug: string | null) {
  const config = modeSlug ? (MODE_DROPDOWNS[modeSlug] ?? { inline: [], drawer: [] }) : { inline: [], drawer: [] }
  const inlineIds = config.inline
  const drawerIds = config.drawer
  // All dropdowns for this mode (used by the config drawer to show everything)
  const allIds = [...inlineIds, ...drawerIds]
  const showMoreButton = drawerIds.length > 0
  return { inlineIds, drawerIds, allIds, showMoreButton }
}

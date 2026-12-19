// Centralized localStorage key registry for the calendar UI.
//
// Keep existing string values stable — changing a key resets the user's saved
// state. New keys must follow the `postory:<area>:<name>` convention.
//
// The `planner` inside several values is deliberate: the feature was renamed to
// Calendar, but every already-stored key still spells it the old way. Renaming
// the VALUES would silently wipe each user's saved view and filters,
// so only the TS identifiers moved.
export const STORAGE_KEYS = {
  // Filters which connection's plan is shown across the calendar.
  // Legacy value preserved to keep existing user state.
  calendarSelectedConnection: "postory-planner-filter-connection-id",
  // Flag set the first time the calendar auto-defaults the selected connection
  // (one connector connected). Once set, the user's explicit choice — including
  // "All accounts" (null) — is respected and we never auto-default again.
  // Legacy value preserved to keep existing user state.
  calendarSelectionInitialized: "postory:planner:selection-initialized",
  // Last calendar view (tab) the user selected. Restored on the next visit
  // when the URL has no explicit ?view= (e.g. landing from the sidebar link or
  // a notification), and by the Calendar half of the Calendar | List toggle.
  // Falls back to Week when unset. A stored "agenda" (the retired List view)
  // is read once as the list mode below.
  // Legacy value preserved to keep existing user state.
  calendarView: "postory:planner:view",
  // The Calendar page's last mode: "list" (the posts list) or unset (the
  // calendar). Wins over calendarView for a visit with no ?view=.
  calendarMode: "postory:calendar:mode",
  // The retired "Show drafts" toggle ("0" = off): only read to retire it.
  calendarShowDrafts: "postory:planner:show-drafts",
  // The calendar's status filter (All · Scheduled · Drafts · Posted · Failed)
  // for a visit with no ?status=; unset is All. Replaced the "Show drafts"
  // toggle above, which is read once and removed.
  calendarStatusFilter: "postory:calendar:status",
  // The posts list's density: "cards" (the default) or "compact" (one line per
  // post), one for every tab; the list is always grouped by date. (Replaced
  // "postory:posts:view", the retired flat / by-date toggle.)
  postsDensity: "postory:posts:density",
  // The composer AI bar's Fix split button: the fix its main part runs
  // ("grammar" · "format" · "fix-format"); unset is grammar.
  composerFixAction: "postory:composer:fix-action",
  // The posts list's last tab (draft · scheduled · published) for a list visit
  // with no ?status=; unset is All. The Archive is never remembered.
  postsListTab: "postory:posts:tab",
  // The Studio chat's Plan tab view: "day" or "week" (the default).
  studioPlanView: "postory:studio:plan-view",
} as const;

export type StorageKey = (typeof STORAGE_KEYS)[keyof typeof STORAGE_KEYS];

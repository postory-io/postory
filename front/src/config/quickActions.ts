export type QuickActionId = "recreate" | "add-hook" | "add-cta" | "translations" | "emoji" | "length"

export const QUICK_ACTIONS_BY_MODE: Record<string, QuickActionId[]> = {
  auto: ["recreate", "translations", "emoji", "length", "add-hook", "add-cta"],
  // "format" is no longer a session mode: a post's Format button and the
  // /fix-format skill format in the chat.
  // Assistant mode answers questions and never edits posts -> no quick actions
  // (explicit empty list overrides the auto fallback in getQuickActionsForMode).
  assistant: [],
}

export const SIMPLE_EMOJI_OPTIONS = [
  { value: "1-2", label: "1-2 emojis" },
  { value: "3-4", label: "3-4 emojis" },
  { value: "more", label: "More emojis" },
  { value: "none", label: "Remove emojis" },
]

type Message = { id: string; defaultMessage: string }

/**
 * The words the UI shows for SIMPLE_EMOJI_OPTIONS / CUT_OPTIONS. Their English
 * `label` is not UI: it is what the chat writes into the instruction it sends
 * the agent ("Add 1-2 emojis."), and the fallback for an option added later.
 */
export const EMOJI_OPTION_LABELS: Record<string, Message> = {
  "1-2": { id: "chat.quick.emoji_1_2", defaultMessage: "1-2 emojis" },
  "3-4": { id: "chat.quick.emoji_3_4", defaultMessage: "3-4 emojis" },
  more: { id: "chat.quick.emoji_more", defaultMessage: "More emojis" },
  none: { id: "chat.quick.emoji_none", defaultMessage: "Remove emojis" },
}

export const CUT_OPTION_LABELS: Record<string, Message> = {
  "100": { id: "studio.formatter.cut_100", defaultMessage: "100 characters" },
  "280": { id: "studio.formatter.cut_280", defaultMessage: "280 (X)" },
  "300": { id: "studio.formatter.cut_300", defaultMessage: "300 (Bluesky)" },
  "500": { id: "studio.formatter.cut_500", defaultMessage: "500 (Threads)" },
  "1000": { id: "studio.formatter.cut_1000", defaultMessage: "1,000 characters" },
  "2500": { id: "studio.formatter.cut_2500", defaultMessage: "2,500 characters" },
}

export const CUT_OPTIONS = [
  { value: "100", label: "100 characters" },
  { value: "280", label: "280 (X)" },
  { value: "300", label: "300 (Bluesky)" },
  { value: "500", label: "500 (Threads)" },
  { value: "1000", label: "1,000 characters" },
  { value: "2500", label: "2,500 characters" },
]

const DEFAULT_QUICK_ACTIONS = QUICK_ACTIONS_BY_MODE.auto

export function getQuickActionsForMode(modeSlug: string | null): QuickActionId[] {
  if (!modeSlug) return DEFAULT_QUICK_ACTIONS
  return QUICK_ACTIONS_BY_MODE[modeSlug] ?? DEFAULT_QUICK_ACTIONS
}

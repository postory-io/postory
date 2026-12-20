import type { BrandKey } from "@/components/mcp/aiClientBrands";

/**
 * The home page's lists, each the one source its rows read (
 * "now we can show only three networks, later many").
 *
 * NETWORKS is what Postory publishes to today: every public network, none the
 * main one; LinkedIn is back;
 * Mastodon, Telegram and Discord need no platform review, so they show from release
 * (Discord 12-20); YouTube since Google verified its scopes,
 * Pinterest since its Standard access,
 * Instagram and Facebook since Meta's App Review;
 * preview networks join on approval.
 * Marketing names it plain "LinkedIn" ("Personal" only where an
 * account is connected — the channel label, `lib/platformNames.ts`).
 * Adding a network is one line here (its key must be a `PlatformBadge`
 * platform); every row that shows networks reads this list.
 */
export interface Network {
  key:
    | "x"
    | "threads"
    | "bluesky"
    | "instagram"
    | "facebook"
    | "tiktok"
    | "pinterest"
    | "linkedin"
    | "youtube"
    | "telegram"
    | "discord"
    | "mastodon";
  label: string;
  /** The name on the network's pill when it differs from `label` (prose keeps `label`). */
  pillLabel?: string;
}

export const NETWORKS: readonly Network[] = [
  // The pill says "X/Twitter" so a visitor who still calls it Twitter finds it.
  { key: "x", label: "X", pillLabel: "X/Twitter" },
  { key: "threads", label: "Threads" },
  { key: "bluesky", label: "Bluesky" },
  { key: "linkedin", label: "LinkedIn" },
  { key: "instagram", label: "Instagram" },
  { key: "facebook", label: "Facebook" },
  { key: "youtube", label: "YouTube" },
  { key: "pinterest", label: "Pinterest" },
  { key: "mastodon", label: "Mastodon" },
  { key: "telegram", label: "Telegram" },
  { key: "discord", label: "Discord" },
];

/**
 * The networks in platform review (`release = "preview"` in back/app/services/networks/):
 * shown with a "Soon" badge, never as live, so no one signs up for one we cannot
 * post to yet. On release a network moves to `NETWORKS` — one line.
 */
export const SOON_NETWORKS: readonly Network[] = [{ key: "tiktok", label: "TikTok" }];

/** "X, Threads, Bluesky, LinkedIn, Instagram, Facebook, YouTube, Pinterest, Mastodon, Telegram and Discord" — the networks in prose, from the same list. */
export function networkNames(networks: readonly Network[] = NETWORKS, locale = "en"): string {
  const labels = networks.map((n) => n.label);
  if (locale !== "en") return new Intl.ListFormat(locale).format(labels);
  if (labels.length <= 1) return labels.join("");
  return `${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]}`;
}

/** The AI apps row under the hero: each connects over MCP or the API. */
export const AI_APPS: readonly BrandKey[] = [
  "chatgpt",
  "claude",
  "grokBot",
  "codex",
  "cursor",
  "gemini",
  "zapier",
  "n8n",
  "make",
];

/** What the hero's last word cycles through; `postory` is Postory's own agent. */
export type CycleKey = BrandKey | "postory";

export interface CycleItem {
  key: CycleKey;
  label: string;
}

export const AGENT_CYCLE: readonly CycleItem[] = [
  { key: "chatgpt", label: "ChatGPT" },
  { key: "claude", label: "Claude" },
  { key: "grokBot", label: "Grok Bot" },
  { key: "muse", label: "Muse" },
  { key: "codex", label: "Codex" },
  { key: "cursor", label: "Cursor" },
  { key: "gemini", label: "Gemini" },
  { key: "n8n", label: "n8n" },
  { key: "make", label: "Make" },
  { key: "zapier", label: "Zapier" },
  { key: "postory", label: "Postory Agent" },
];

/** How long each word holds before the next flips in. */
export const CYCLE_MS = 2400;

export function nextCycleIndex(index: number, length: number = AGENT_CYCLE.length): number {
  return length > 0 ? (index + 1) % length : 0;
}

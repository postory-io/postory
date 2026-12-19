import type { HomePrefillMode } from "@/components/start/homePrefill";

import type { ShowcaseItem, ShowcaseKind, ShowcaseSource, StatMetric } from "./types";

/**
 * A real count, rounded DOWN so it never says more than is true, with "+" when
 * rounded: 28 → "28", 437 → "430+", 1,793 → "1,790+", 12,437 → "12,400+"
 * (three significant figures from a thousand up).
 */
export function formatStat(value: number, locale: string = "en"): string {
  const n = Math.max(0, Math.floor(value));
  const digits = String(n).length;
  const step = digits >= 4 ? 10 ** (digits - 3) : digits === 3 ? 10 : 1;
  const down = Math.floor(n / step) * step;
  return `${down.toLocaleString(locale, { useGrouping: "always" })}${down < n ? "+" : ""}`;
}

/** Where an example was made, as its badge names it. */
export const SOURCE_LABEL: Record<ShowcaseSource, string> = {
  postory_agent: "Postory Agent",
  chatgpt: "ChatGPT",
  claude: "Claude",
  n8n: "n8n",
  api: "API",
};

/** The figures' names, as `GET /api/public/stats` labels them. */
export const STAT_LABEL: Record<StatMetric["key"], string> = {
  users: "Creators",
  posts_created: "Posts created",
  posts_published: "Posts published",
  ai_images: "AI images",
  ai_videos: "AI videos",
};

/** "Try this prompt": what the composer is asked for. */
export function prefillMode(kind: ShowcaseKind): Exclude<HomePrefillMode, "format"> {
  if (kind === "video") return "video";
  if (kind === "image" || kind === "carousel") return "image";
  return "post";
}

/**
 * A thread's parts: its text split at a line holding only "---", else (the
 * catalog's own shape today) at its blank lines. Any other kind is one part.
 */
export function threadParts(item: Pick<ShowcaseItem, "kind" | "text">): string[] {
  const text = (item.text ?? "").trim();
  if (!text) return [];
  if (item.kind !== "thread") return [text];
  // Posts split by a line of "---"; a text with none splits on blank lines.
  const rule = /\n[ \t]*-{3,}[ \t]*\n/;
  return text
    .split(rule.test(text) ? rule : /\n[ \t]*\n/)
    .map((part) => part.trim())
    .filter(Boolean);
}

/** The first video of an example, else null. */
export function firstVideo(item: ShowcaseItem) {
  return item.media.find((m) => m.media_type === "video") ?? null;
}

/**
 * A picture's URL through the site's own image optimizer, 1080 px wide: an ~80 KB webp in place of a 0.5 MB
 * 1800x2250 original, still sharp in a board column (at most ~430 CSS px) on a 2.5x phone. 1080 is one of Next's
 * default sizes and 75 a listed `images.qualities` value — any other answers 400. A video, or an SVG (the
 * optimizer refuses SVG), keeps its own URL.
 */
export function boardImageSrc(m: { url: string; media_type: string; mime_type: string }): string {
  if (m.media_type !== "image" || m.mime_type === "image/svg+xml") return m.url;
  return `/_next/image?url=${encodeURIComponent(m.url)}&w=1080&q=75`;
}

/** An author's picture, at most ~48 CSS px wide: the optimizer's 128 px. */
export function avatarSrc(url: string): string {
  return `/_next/image?url=${encodeURIComponent(url)}&w=128&q=75`;
}

/**
 * A number and its unit kept on one line ("10 s", "9:16 video" stays as written):
 * the space between a figure and s, sec, seconds, min, px or % becomes a no-break space.
 */
export function keepUnits(text: string): string {
  return text.replace(/(\d) (?=(?:s|sec|secs|seconds|min|mins|minutes|px|%)\b)/g, "$1\u00a0");
}

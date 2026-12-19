/**
 * The site's examples as `GET /api/public/showcase` returns them: each one made in the Postory Showcase account by the real product,
 * chosen and ordered by a curator. One list feeds the home, the product pages and the app's gallery.
 */
export type ShowcaseKind = "video" | "image" | "carousel" | "text" | "thread" | "automation";

export type ShowcaseSource = "postory_agent" | "claude" | "chatgpt" | "n8n" | "api";

/** Where on the site an example shows (a curator ticks one or more per example). */
export type ShowcasePlacement =
  | "home_reel"
  | "home_create"
  | "home_video"
  | "home_board"
  | "video_page"
  | "image_page"
  | "studio_page"
  | "connector_page"
  | "app_gallery";

export interface ShowcaseMedia {
  url: string;
  media_type: "video" | "image";
  mime_type: string;
  width: number | null;
  height: number | null;
  duration_seconds: number | null;
}

export interface ShowcaseItem {
  id: string;
  kind: ShowcaseKind;
  /** The network it is drawn for (`lib/platformNames` ids); null: no network's look. */
  network: string | null;
  source: ShowcaseSource;
  title: string;
  /** The exact prompt it was made from ("Try this prompt"). */
  prompt: string;
  /** The post's text (text, thread: parts split by a blank line before "2/", see `threadParts`). */
  text: string | null;
  media: ShowcaseMedia[];
  poster_url: string | null;
  /** Who it is posted as: a made-up creator or brand; null: Postory itself. */
  author: { name: string; handle: string; avatar_url?: string | null } | null;
  position: number;
}

/** One "Postory in numbers" figure (`GET /api/public/stats`): real counts, test accounts left out. */
export interface StatMetric {
  key: "users" | "posts_created" | "posts_published" | "ai_images" | "ai_videos";
  value: number;
  label: string;
}

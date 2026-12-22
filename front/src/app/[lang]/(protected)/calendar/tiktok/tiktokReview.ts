import { ApiError } from "@/services/api";

export type FileItem = { id: string; url: string; name: string; type: string; duration: number | null };

export interface Creator {
  creator_username: string;
  creator_nickname: string;
  creator_avatar_url: string;
  privacy_level_options: string[];
  max_video_post_duration_sec: number;
  comment_disabled: boolean;
  duet_disabled: boolean;
  stitch_disabled: boolean;
}

export interface Preview {
  previous_delivery: string | null;
  version: string;
  caption: string;
  media: FileItem[];
  scopes: string[];
  creator: Creator | null;
  account: string;
  /** What the choices start at: `is_aigc` on when the post holds an AI-made video. */
  defaults?: { is_aigc: boolean };
}

/** The audiences branded content may use (TikTok: public or friends; `tiktok_consent.validate` agrees). */
export const BRANDED_AUDIENCES = ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS"];

export const MUSIC_URL = "https://www.tiktok.com/legal/page/global/music-usage-confirmation/en";
export const BRANDED_POLICY_URL = "https://www.tiktok.com/legal/page/global/bc-policy/en";

export const TITLE_MAX = 90;
export const CAPTION_MAX = 2200;

/** What went wrong, by the server's code (never its words). */
export type Issue =
  | "restricted" | "incomplete" | "unavailable" | "changed" | "permission" | "cannot_post" | "failed";

export function issueOf(error: unknown, fallback: Issue): Issue {
  if (!(error instanceof ApiError)) return fallback;
  const provider = error.body?.provider_code ?? error.body?.tiktok_code;
  if (error.code === "tiktok_creator_cannot_post") return "cannot_post";
  if (error.code === "tiktok_preview_changed") return "changed";
  // token_expired: the token preflight found the grant dead (connection_token_preflight.py);
  // reconnect_required: the account needs reconnecting. token_check_unavailable is a retry, not these.
  if (error.code === "tiktok_publish_scope_missing" || error.code === "token_expired" ||
      error.code === "reconnect_required" || provider === "scope_not_authorized" || error.status === 401) {
    return "permission";
  }
  if (error.status === 403) return "restricted";
  return fallback;
}

/**
 * The review of the post's next TikTok account, or null when none waits: the link
 * names each as `next=<account>[@<time>]` (`tiktok_consent.preview_required`).
 */
export function nextReviewHref(params: URLSearchParams): string | null {
  const post = params.get("post");
  const [next, ...rest] = params.getAll("next");
  if (!post || !next) return null;
  const [account, at] = next.split("@");
  const query = new URLSearchParams({ post, account });
  if (at) query.set("at", at);
  rest.forEach((item) => query.append("next", item));
  return "/calendar/tiktok?" + query.toString();
}

/** `{ date: "yyyy-MM-dd", time: "HH:mm" }` in the browser's zone, or empty parts. */
export function localParts(value: string | null): { date: string; time: string } {
  const at = value ? new Date(value) : null;
  if (!at || !Number.isFinite(at.getTime())) return { date: "", time: "" };
  const local = new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString();
  return { date: local.slice(0, 10), time: local.slice(11, 16) };
}

/** The next whole hour, local `HH:mm`: the time a picked date starts with. */
export function nextHour(now = new Date()): string {
  return String((now.getHours() + 1) % 24).padStart(2, "0") + ":00";
}

export function scheduledAt(date: string, time: string): Date | null {
  if (!date || !time) return null;
  const at = new Date(`${date}T${time}:00`);
  return Number.isFinite(at.getTime()) ? at : null;
}

/** Whole minutes and leftover seconds of a duration. */
export function minutesSeconds(total: number): { minutes: number; seconds: number } {
  const rounded = Math.round(total);
  return { minutes: Math.floor(rounded / 60), seconds: rounded % 60 };
}

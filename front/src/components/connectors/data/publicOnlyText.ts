import type { MessageDescriptor } from "react-intl";

/**
 * TikTok's Display API (video.list) returns an account's public videos only: a
 * private account, or one whose videos are all private, reads none. Every empty
 * posts list of a TikTok channel says so (TikTok app review r1) — the account
 * Data page, its read-only views and Analytics.
 */
export function sharesPublicOnly(platform: string | null | undefined): boolean {
  return platform === "tiktok";
}

export const PUBLIC_ONLY_TEXT = {
  title: { id: "connectors.tiktok.public_only_title", defaultMessage: "TikTok shares only public videos." },
  hint: {
    id: "connectors.tiktok.public_only_hint",
    defaultMessage: "Your public videos and their views, likes, comments and shares appear here.",
  },
} satisfies Record<string, MessageDescriptor>;

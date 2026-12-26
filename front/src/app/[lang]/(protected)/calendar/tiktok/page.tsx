import { redirect } from "next/navigation";

import { calendarPostUrl } from "@/lib/postsListUrl";

/**
 * TikTok posts were confirmed here until 2026-12-25; they are set up in the
 * composer now, like every network's. A link already sent (a
 * chat, an AI app, an email) opens its post in the calendar.
 */
export default async function OldTikTokReview({ searchParams }: { searchParams: Promise<{ post?: string | string[] }> }) {
  const { post } = await searchParams;
  redirect(typeof post === "string" && post ? calendarPostUrl(post) : "/calendar");
}

import type { IntlShape } from "react-intl"
import { keyedReads } from "@/lib/keyedReads"
import { apiRequest } from "@/services/api"
import type { components } from "@/types/api.generated"
import type { PostMedia } from "@/types/post"

/** What a TikTok account allows for a post now: its audiences, what it turned off, its longest video. */
export type TikTokCreator = components["schemas"]["TikTokCreatorChoices"]

const creators = keyedReads((id) => apiRequest<TikTokCreator>(`/api/accounts/tiktok/${encodeURIComponent(id)}/creator`))

export const useTikTokCreators = creators.useReads
export const rereadTikTokCreators = creators.refresh

/** The audiences TikTok takes branded content for (the server's `TIKTOK_BRANDED_AUDIENCES`). */
export const BRANDED_AUDIENCES: readonly unknown[] = ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS"]

/** Published on the profile; else sent to the TikTok inbox, where its owner finishes it. */
export function postsDirectly(values: Record<string, unknown>): boolean {
  return values.post_mode !== "MEDIA_UPLOAD"
}

/** The post is a paid partnership: TikTok's Branded Content Policy applies to it too. */
export function isBranded(values: Record<string, unknown>): boolean {
  return postsDirectly(values) && values.brand_content_toggle === true
}

type Formatter = Pick<IntlShape, "formatMessage">

function span(intl: Formatter, total: number): string {
  const rounded = Math.round(total)
  const minutes = Math.floor(rounded / 60)
  const seconds = rounded % 60
  if (minutes && seconds) {
    return intl.formatMessage({ id: "tiktok.review.span_min_sec", defaultMessage: "{minutes} min {seconds} s" }, { minutes, seconds })
  }
  return minutes
    ? intl.formatMessage({ id: "tiktok.review.span_min", defaultMessage: "{minutes} min" }, { minutes })
    : intl.formatMessage({ id: "tiktok.review.span_sec", defaultMessage: "{seconds} s" }, { seconds })
}

/** What this account refuses in the post as TikTok would at send, said now; null when fine or not known yet. */
export function tiktokAccountIssue(
  intl: Formatter, creator: TikTokCreator | undefined, values: Record<string, unknown>, first: PostMedia | undefined,
): string | null {
  if (!creator || !postsDirectly(values)) return null
  const audience = values.privacy_level
  if (audience && !creator.options.some((option) => option.value === audience)) {
    return intl.formatMessage(
      { id: "composer.validation.setting_missing", defaultMessage: "choose {field} in its settings" },
      { field: intl.formatMessage({ id: "posts.platform_settings.audience", defaultMessage: "Audience" }) },
    )
  }
  if (audience && isBranded(values) && !BRANDED_AUDIENCES.includes(audience)) {
    return intl.formatMessage({ id: "tiktok.review.branded_private", defaultMessage: "Branded content visibility cannot be set to private." })
  }
  const limit = creator.creator.max_video_seconds
  const length = first?.mediaType === "video" ? first.durationSeconds : undefined
  return limit && length && length > limit
    ? intl.formatMessage(
      { id: "tiktok.review.duration_over", defaultMessage: "This video is {length}. This account can post videos up to {limit}." },
      { length: span(intl, length), limit: span(intl, limit) },
    )
    : null
}

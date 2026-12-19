"use client"

import { Ellipsis, Share2 } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { NETWORK_SETTING_WORDS } from "@/components/post/networkSettingsMessages"
import { CardAvatar, CardMedia, CardRoot, CardText, usePartTimes } from "./parts"
import type { NetworkCardProps } from "./types"

const text = (value: unknown): string => (typeof value === "string" ? value.trim() : "")

/** A wall-clock time at the business (`YYYY-MM-DDTHH:MM`, no zone), or null. */
function localTime(value: unknown): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(text(value))
  if (!match) return null
  const [, y, m, d, h, min] = match.map(Number)
  return new Date(y, m - 1, d, h, min)
}

/** "Nov 28, 10:00 AM – Nov 30, 6:00 PM" (an offer: its days only), as Google prints a post's dates. */
function datesLine(intl: IntlShape, start: Date | null, end: Date | null, withTime: boolean): string | null {
  const format: Intl.DateTimeFormatOptions = withTime
    ? { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }
    : { month: "short", day: "numeric" }
  if (start && end) return intl.formatDateTimeRange(start, end, format)
  const one = start ?? end
  return one ? intl.formatDate(one, format) : null
}

/**
 * Google Business Profile (a local post as Search and Maps show it): the
 * location's name and the time; the photo at 4:3; an event's or offer's title
 * and dates; the text; an offer's code, its redeem link and terms; the button
 * (Book, Order online, Learn more…) on an update or an event. No counts: a local
 * post has none.
 */
export function GoogleBusinessCard({ post, hideAuthor = false, hideEngagement = false, firstText, firstMedia, onOpen, className }: NetworkCardProps) {
  const intl = useIntl()
  const times = usePartTimes(post)
  const { author, postType } = post
  const settings = post.settings ?? {}
  const first = post.parts[0] ?? { content: "", media: [] }
  const kind = postType?.id || text(settings.post_type) || "update"
  const headed = kind === "event" || kind === "offer"
  const title = headed ? text(settings.event_title) : ""
  const dates = headed ? datesLine(intl, localTime(settings.event_start), localTime(settings.event_end), kind === "event") : null
  const action = text(settings.call_to_action)
  const button = kind !== "offer" && action && action !== "NONE" ? NETWORK_SETTING_WORDS["google_business.call_to_action"]?.options?.[action] : undefined
  const code = kind === "offer" ? text(settings.offer_coupon_code) : ""
  const redeem = kind === "offer" ? text(settings.offer_redeem_url) : ""
  const terms = kind === "offer" ? text(settings.offer_terms) : ""
  const pad = hideAuthor ? "" : "px-4"

  return (
    <CardRoot platform="google_business" postType={postType?.id} onOpen={onOpen} className={className}>
      {!hideAuthor && (
        <div className="flex items-center gap-3 px-4 pb-3 pt-3.5">
          <CardAvatar author={author} size={40} />
          <div className="min-w-0 flex-1 leading-tight">
            <p className="truncate text-[15px] font-semibold text-ink">{author.name}</p>
            {times[0] && <p className="mt-0.5 text-[13px] text-faint">{times[0]}</p>}
          </div>
          <Ellipsis aria-hidden className="size-5 shrink-0 text-faint" />
        </div>
      )}
      <div className={pad}>
        {firstMedia !== undefined ? firstMedia : <CardMedia preset="google_business" media={first.media} />}
      </div>
      <div className={hideAuthor ? "pt-3" : "px-4 pb-4 pt-3"}>
        {(title || dates) && (
          <div data-testid="network-card-gbp-header" className="mb-2">
            {title && <p className="break-words text-[16px] font-semibold leading-snug text-ink">{title}</p>}
            {dates && <p className="mt-0.5 text-[13px] text-faint">{dates}</p>}
          </div>
        )}
        {firstText !== undefined ? firstText : <CardText platform="google_business" text={first.content} className="text-[14px] leading-[1.45]" />}
        {code && (
          <div data-testid="network-card-gbp-code" className="mt-3 rounded-[8px] border border-dashed border-line2 px-3 py-2 text-center">
            <p className="text-[12px] text-faint">
              {intl.formatMessage(NETWORK_SETTING_WORDS["google_business.offer_coupon_code"].label)}
            </p>
            <p className="font-mono text-[16px] font-semibold tracking-wide text-ink">{code}</p>
          </div>
        )}
        {redeem && (
          <p className="mt-2 text-[14px] font-medium text-[#1a73e8] dark:text-[#8ab4f8]">
            {intl.formatMessage({ id: "network_card.gbp.redeem", defaultMessage: "Redeem online" })}
          </p>
        )}
        {terms && <p className="mt-2 line-clamp-2 text-[12px] text-faint">{terms}</p>}
        <div aria-hidden className="mt-3 flex items-center gap-3">
          {button && (
            <span data-testid="network-card-gbp-button" className="rounded-full border border-line2 px-4 py-2 text-[14px] font-medium text-[#1a73e8] dark:text-[#8ab4f8]">
              {intl.formatMessage(button)}
            </span>
          )}
          {!hideEngagement && <Share2 className="ml-auto size-[18px] text-faint" strokeWidth={1.75} />}
        </div>
      </div>
    </CardRoot>
  )
}

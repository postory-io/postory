"use client"

import { createElement } from "react"
import type { LucideIcon } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { cn } from "@/lib/utils"

/** The pieces Facebook's and LinkedIn's cards share. */

/** A reactions cluster: small discs overlapping, each its own colour and glyph. */
export function Reactions({ items, large = false }: { items: [LucideIcon, string][]; large?: boolean }) {
  return (
    <span aria-hidden className="flex -space-x-1">
      {items.map(([icon, bg], i) => (
        <span key={i} className={cn("flex items-center justify-center rounded-full ring-2 ring-card", large ? "size-5" : "size-[18px]", bg)} style={{ zIndex: items.length - i }}>
          {createElement(icon, { className: cn("fill-white text-white", large ? "size-3" : "size-2.5"), strokeWidth: 2 })}
        </span>
      ))}
    </span>
  )
}

/** A labelled action of the bar under the post; `stacked` (LinkedIn on a narrow card): the label under its icon. */
export function BarAction({ icon, label, stacked = false }: { icon: LucideIcon; label: string; stacked?: boolean }) {
  return (
    <span className={cn("flex flex-1 items-center justify-center gap-1.5", stacked && "flex-col gap-0.5 @[26rem]/card:flex-row @[26rem]/card:gap-1.5")}>
      {createElement(icon, { "aria-hidden": true, strokeWidth: 1.75, className: "size-[18px] shrink-0" })}
      <span className={stacked ? "text-[11.5px] @[26rem]/card:text-[13.5px]" : "text-[13.5px]"}>{label}</span>
    </span>
  )
}

export const commentsLabel = (intl: IntlShape, count: number) =>
  intl.formatMessage(
    { id: "start.gallery.comments", defaultMessage: "{count, plural, one {# comment} other {# comments}}" },
    { count },
  )

/** "Like", "Comment", "Share", "Repost", "Send", "Reply": the networks' own words on their bars. */
export function useBarWords() {
  const intl = useIntl()
  return {
    like: intl.formatMessage({ id: "start.gallery.action.like", defaultMessage: "Like" }),
    comment: intl.formatMessage({ id: "start.gallery.action.comment", defaultMessage: "Comment" }),
    share: intl.formatMessage({ id: "start.gallery.action.share", defaultMessage: "Share" }),
    repost: intl.formatMessage({ id: "start.gallery.action.repost", defaultMessage: "Repost" }),
    send: intl.formatMessage({ id: "start.gallery.action.send", defaultMessage: "Send" }),
    reply: intl.formatMessage({ id: "network_card.action.reply", defaultMessage: "Reply" }),
  }
}

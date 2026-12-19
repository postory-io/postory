"use client"

import { Archive } from "lucide-react"
import { useIntl } from "react-intl"

import { MONO_META_CLASS, StatusDot } from "@/components/studio/chassis"
import { formatSlotTime, placementNetworks } from "@/components/studio/workspace/placementText"
import type { StudioAccountRef } from "@/components/studio/workspace/types"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import type { ArchiveOffer } from "@/types/session"

/**
 * The archive the last Studio reply offers, one card for the
 * board and the calendar alike.
 *
 * Words never archive — a misread "these two", a pasted draft or a model can name the
 * wrong posts — so every archive asked for in words lists its posts here and waits:
 * "Archive N posts" sends `intent: "archive_posts"` with the offer's id (the server
 * archives exactly these, if they can still go), Cancel dismisses it and nothing moves.
 */
export function ArchiveOfferButton({
  offer,
  accounts,
  disabled,
  onArchive,
  onDismiss,
}: {
  offer: ArchiveOffer | null | undefined
  accounts: StudioAccountRef[]
  disabled?: boolean
  onArchive: (offerId: string, label: string) => void
  onDismiss: (offerId: string) => void
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  if (!offer || offer.posts.length === 0) return null
  const count = offer.posts.length

  if (offer.dismissed) {
    return (
      <div className="flex w-full max-w-[88%] items-center gap-2 py-1" data-testid="archive-offer-dismissed">
        <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><StatusDot tone="idle" /></span>
        <span className="truncate text-[12.5px] text-faint">
          {formatMessage({ id: "studio.archive_offer.dismissed", defaultMessage: "Cancelled — nothing was archived" })}
        </span>
      </div>
    )
  }

  const title = formatMessage(
    { id: "studio.archive_offer.title", defaultMessage: "{count, plural, one {Archive this post?} other {Archive these # posts?}}" },
    { count },
  )
  const label = formatMessage(
    { id: "studio.archive_offer.confirm", defaultMessage: "{count, plural, one {Archive post} other {Archive # posts}}" },
    { count },
  )

  return (
    <section
      data-testid="archive-offer"
      aria-label={title}
      className="mb-4 w-full max-w-[88%] rounded-xl border border-line2 bg-panel shadow-card"
    >
      <header className="border-b border-line2 px-4 py-2.5">
        <span className={cn("text-spot-text", MONO_META_CLASS)}>{title}</span>
      </header>
      <ul className="divide-y divide-line2">
        {offer.posts.map((post) => {
          const meta = [
            placementNetworks(post.connectionIds, accounts) || null,
            post.at ? formatSlotTime(post.at, intl) : null,
          ].filter(Boolean).join(" · ")
          return (
            <li key={post.sessionPostId ?? post.postId} className="px-4 py-2.5" data-testid="archive-offer-post">
              <p translate="no" className="notranslate line-clamp-2 text-[13px] leading-snug text-ink">
                {post.preview || formatMessage({ id: "studio.archive_offer.no_text", defaultMessage: "(no text)" })}
              </p>
              {meta && <p className="mt-0.5 truncate text-[11.5px] text-dim" suppressHydrationWarning>{meta}</p>}
            </li>
          )
        })}
      </ul>
      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line2 px-4 py-3">
        <Button type="button" variant="ghost" size="sm" className="max-sm:h-10" disabled={disabled} onClick={() => onDismiss(offer.offerId)}>
          {formatMessage({ id: "studio.archive_offer.cancel", defaultMessage: "Cancel" })}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="max-sm:h-10"
          disabled={disabled}
          onClick={() => onArchive(offer.offerId, label)}
        >
          <Archive className="size-4" />
          {label}
        </Button>
      </div>
    </section>
  )
}

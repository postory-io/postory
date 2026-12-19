"use client";

import { CalendarClock, Loader2, Send } from "lucide-react";
import { useIntl, type IntlShape } from "react-intl";

import { Button } from "@/components/ui/button";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { MONO_META_CLASS, StatusDot } from "@/components/studio/chassis";
import { formatSlotTime, placementNetworks } from "@/components/studio/workspace/placementText";
import type { PublishOfferView, StudioAccountRef } from "@/components/studio/workspace/types";
import { cn } from "@/lib/utils";
import { PublishPreviewBlocks } from "./PublishPreviewBlocks";
import type { StudioPaceWarning } from "@/types/session";
import { PublishCostRow } from "@/components/chat/cards/chatCardCharge";

export interface PublishConfirmCardProps {
  offer: PublishOfferView;
  accounts: StudioAccountRef[];
  /** `expired`: its 10 minutes ran out; `inactive`: a later reply replaced or dropped it. */
  state?: "offered" | "publishing" | "published" | "expired" | "inactive";
  /** Another turn is running: the buttons wait. */
  disabled?: boolean;
  onConfirm?: (offer: PublishOfferView) => void;
  onDismiss?: (offer: PublishOfferView) => void;
  /** The gentler choice beside Publish now when the pace warns: queue it at `offer.scheduleAt`. */
  onScheduleAt?: (offer: PublishOfferView) => void;
}

/** One account's pace warning, in words: Publish now still publishes. */
function paceWarningText(warning: StudioPaceWarning, network: string, intl: IntlShape): string {
  const values = { network };
  if (warning.code === "duplicate_content") {
    return intl.formatMessage(
      { id: "studio.publish_card.pace_duplicate", defaultMessage: "{network} already got the same text in the last 24 hours — repeating it can look like spam." },
      values,
    );
  }
  if (warning.code === "daily_post_limit" || warning.code === "reply_daily_limit") {
    return intl.formatMessage(
      { id: "studio.publish_card.pace_daily", defaultMessage: "{network} is at its daily post limit — posting more today can hurt reach." },
      values,
    );
  }
  if (warning.minutesAgo !== null) {
    return intl.formatMessage(
      {
        id: "studio.publish_card.pace_recent",
        defaultMessage: "{network} got a post {minutes, plural, =0 {just now} one {# minute ago} other {# minutes ago}} — posting again this soon can hurt reach.",
      },
      { ...values, minutes: warning.minutesAgo },
    );
  }
  return intl.formatMessage(
    { id: "studio.publish_card.pace_close", defaultMessage: "{network} has another post very close to now — posting this often can hurt reach." },
    values,
  );
}

/**
 * The chat's one big card: the confirmation before a post goes out now — what
 * goes where, its price if it has one, and the button. A typed "yes" never publishes;
 * only this button does.
 */
export function PublishConfirmCard({ offer, accounts, state = "offered", disabled, onConfirm, onDismiss, onScheduleAt }: PublishConfirmCardProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const warnings = offer.paceWarnings ?? [];
  const targets = offer.accountIds
    .map((id) => accounts.find((account) => account.id === id))
    .filter((account): account is StudioAccountRef => !!account);
  const networks = placementNetworks(offer.accountIds, accounts);

  return (
    <section
      data-testid="publish-confirm-card"
      aria-label={formatMessage({ id: "studio.publish_card.label", defaultMessage: "Publish now" })}
      className="w-full max-w-[88%] rounded-xl border border-line2 bg-panel shadow-card"
    >
      <header className="flex items-center gap-2 border-b border-line2 px-4 py-2.5">
        <span className={cn("text-spot-text", MONO_META_CLASS)}>
          {formatMessage({ id: "studio.publish_card.eyebrow", defaultMessage: "Publish now" })}
        </span>
        <div className="ml-auto flex items-center -space-x-1.5">
          {targets.map((account) => (
            <PlatformAvatar
              key={account.id}
              platform={account.platform}
              avatarUrl={account.platform_avatar_url}
              username={account.platform_username}
              displayName={account.platform_display_name}
              size={22}
              badgeSize={16}
              className="ring-2 ring-panel"
            />
          ))}
        </div>
      </header>

      {offer.previews && offer.previews.length > 0 ? (
        <PublishPreviewBlocks previews={offer.previews} accounts={accounts} />
      ) : (
        <blockquote translate="no" className="border-b border-line2 bg-card px-4 py-3 notranslate">
          {/* Faded, not line-clamped: a clamp over pre-wrapped paragraphs ends on a lone "…" row. */}
          <p className="max-h-[9.5rem] overflow-hidden whitespace-pre-wrap text-[15px] leading-relaxed text-ink [mask-image:linear-gradient(to_bottom,black_65%,transparent)]">
            {offer.previewText}
          </p>
        </blockquote>
      )}

      {warnings.length > 0 && (state === "offered" || state === "publishing") && (
        <ul data-testid="publish-pace-warnings" className="space-y-1 border-b border-line2 px-4 py-2.5">
          {warnings.map((warning) => (
            <li key={`${warning.connectionId}-${warning.code}`} className="flex items-start gap-2 text-sm text-ink">
              <span aria-hidden className="flex h-5 shrink-0 items-center"><StatusDot tone="wait" /></span>
              <span>{paceWarningText(warning, placementNetworks([warning.connectionId], accounts) || formatMessage({ id: "studio.publish_card.pace_this_account", defaultMessage: "This channel" }), intl)}</span>
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3">
        <dl className="min-w-[11rem] flex-1 space-y-1 text-sm">
          <div className="flex gap-2">
            <dt className="shrink-0 text-dim">{formatMessage({ id: "studio.publish_card.where", defaultMessage: "Goes to" })}</dt>
            <dd className="truncate text-ink">{networks}</dd>
          </div>
          <PublishCostRow credits={offer.credits} />
        </dl>

        {state === "published" ? (
          <p className={cn("flex items-center gap-2 text-dim", MONO_META_CLASS)}>
            <StatusDot tone="run" />
            {formatMessage({ id: "studio.publish_card.done", defaultMessage: "Published" })}
          </p>
        ) : state === "expired" ? (
          <p className="text-sm text-dim">
            {formatMessage({ id: "studio.publish_card.expired", defaultMessage: "This offer expired. Ask again to publish." })}
          </p>
        ) : state === "inactive" ? (
          <p className="text-sm text-dim">
            {formatMessage({ id: "studio.publish_card.inactive", defaultMessage: "This offer is no longer active. Use Publish now… on the post to offer again." })}
          </p>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            {onDismiss && (
              <Button variant="ghost" size="sm" disabled={disabled || state === "publishing"} onClick={() => onDismiss(offer)}>
                {formatMessage({ id: "studio.publish_card.not_now", defaultMessage: "Not now" })}
              </Button>
            )}
            {offer.scheduleAt && onScheduleAt && (
              <Button variant="outline" size="sm" disabled={disabled || state === "publishing"} onClick={() => onScheduleAt(offer)} suppressHydrationWarning>
                <CalendarClock className="size-3.5" />
                {formatMessage(
                  { id: "studio.card.schedule_at", defaultMessage: "Schedule at {time}" },
                  { time: formatSlotTime(offer.scheduleAt, intl) },
                )}
              </Button>
            )}
            <Button variant="accent" size="sm" disabled={disabled || state === "publishing" || !onConfirm} onClick={() => onConfirm?.(offer)}>
              {state === "publishing" ? <Loader2 className="size-3.5 animate-spin" /> : <Send className="size-3.5" />}
              {formatMessage({ id: "studio.publish_card.confirm", defaultMessage: "Publish now" })}
            </Button>
          </div>
        )}
      </div>
    </section>
  );
}

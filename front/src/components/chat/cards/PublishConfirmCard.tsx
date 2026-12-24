"use client";

import { useIntl } from "react-intl";

import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { MONO_META_CLASS } from "@/components/studio/chassis";
import { placementNetworks } from "@/components/studio/workspace/placementText";
import type { PublishOfferView, StudioAccountRef } from "@/components/studio/workspace/types";
import { cn } from "@/lib/utils";
import { PublishPreviewBlocks } from "./PublishPreviewBlocks";
import { PublishCostRow } from "@/components/chat/cards/chatCardCharge";

/**
 * What an old chat's publish confirmation offered: what went where, closed. Since 12-23 the chat publishes on
 * the user's word and no card asks.
 */
export function PublishConfirmCard({ offer, accounts }: { offer: PublishOfferView; accounts: StudioAccountRef[] }) {
  const { formatMessage } = useIntl();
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

      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3">
        <dl className="min-w-[11rem] flex-1 space-y-1 text-sm">
          <div className="flex gap-2">
            <dt className="shrink-0 text-dim">{formatMessage({ id: "studio.publish_card.where", defaultMessage: "Goes to" })}</dt>
            <dd className="truncate text-ink">{networks}</dd>
          </div>
          <PublishCostRow credits={offer.credits} />
        </dl>

        <p className="text-sm text-dim">
          {formatMessage({ id: "studio.publish_card.inactive", defaultMessage: "This offer is no longer active. Ask again, or use Publish now… on the post." })}
        </p>
      </div>
    </section>
  );
}

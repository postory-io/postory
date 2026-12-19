"use client";

import { useIntl } from "react-intl";

import { namesCredits } from "@/components/media/aiPriceText";
import { ViewerRow } from "@/components/media/viewerParts";

/** A video's viewer: what making it charged. */
export function VideoChargedRow({ credits }: { credits: number | null }) {
  const { formatMessage } = useIntl();
  return credits === null || !namesCredits(credits) ? null : (
    <ViewerRow label={formatMessage({ id: "ai_video.chat.credits_label", defaultMessage: "Cost" })} testId="video-viewer-credits">
      {formatMessage(
        { id: "ai_video.chat.charged", defaultMessage: "{credits, plural, =0 {No credits charged} one {# credit charged} other {# credits charged}}" },
        { credits },
      )}
    </ViewerRow>
  );
}

/** A video's confirm card, before it starts: nothing is charged until Generate. */
export function VideoConfirmChargeNote({ price }: { price: number | null }) {
  const { formatMessage } = useIntl();
  return !namesCredits(price) ? null : (
    <span className="text-xs text-faint sm:ml-auto" data-testid="video-confirm-note">
      {formatMessage({ id: "ai_video.confirm.note", defaultMessage: "Nothing is charged until you press Generate." })}
    </span>
  );
}

/** A publish confirm card: what the publish costs, when it is charged (an X link, X posts past the plan, no plan). */
export function PublishCostRow({ credits }: { credits: number }) {
  const { formatMessage } = useIntl();
  return credits > 0 ? (
    <div className="flex gap-2">
      <dt className="shrink-0 text-dim">{formatMessage({ id: "studio.publish_card.cost", defaultMessage: "Costs" })}</dt>
      <dd className="text-ink tabular-nums">
        {formatMessage(
          { id: "studio.publish_card.credits", defaultMessage: "{count, plural, one {# credit} other {# credits}}" },
          { count: credits },
        )}
      </dd>
    </div>
  ) : null;
}

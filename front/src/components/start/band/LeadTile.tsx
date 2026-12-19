"use client";

import { useState } from "react";
import { useIntl } from "react-intl";

import { useNetworks } from "@/contexts/NetworksContext";

import type { BandMedia } from "./bandMedia";
import { BandLoop } from "./BandLoop";
import { BlockButton, type BlockHandlers } from "./BlockButton";
import { bandValues, type BlockCta, type BoardForm, type BlockId, type LeadTile as Lead } from "./board";
import { EyebrowText, HideX, viewAttrs } from "./parts";

/**
 * The big tile: the one thing worth this user's next click. Always a dark
 * tile (the captures are dark Postory windows): its loop plays at the right,
 * bleeding off the edge under a scrim; the eyebrow, a big title, one line and
 * ONE lime pill sit bottom-left over it (an optional setup step: a quiet Skip beside it).
 * The loop's pause/play disc sits top right, left of the Hide X when there is one.
 */
export function LeadTile({
  lead,
  media,
  handlers,
  onHide,
}: {
  lead: Lead;
  media: BandMedia;
  handlers: BlockHandlers;
  onHide: (dismissKey: string, block: BlockId, entry: string, form: BoardForm) => void;
}) {
  const intl = useIntl();
  // A line may name the networks this server offers: it is drawn again when their catalog arrives.
  useNetworks();
  const title = intl.formatMessage(lead.title, bandValues(intl, lead.title));
  // The loop sits under the scrim with no pointer events: its pause/play disc renders here, above it.
  const [pauseHost, setPauseHost] = useState<HTMLElement | null>(null);
  return (
    <article
      className="sb-lead"
      data-tone={lead.kind}
      data-testid="start-lead"
      data-id={lead.id}
      data-block={lead.block}
      aria-labelledby="start-lead-title"
      {...viewAttrs(lead.block, lead.id, 0, "lead")}
    >
      <div className="sb-lead-media">
        <BandLoop
          media={media}
          loop={lead.media}
          label={lead.mediaLabel ? intl.formatMessage(lead.mediaLabel) : title}
          pauseHost={pauseHost}
        />
      </div>
      <div className="sb-lead-scrim" aria-hidden />
      <div className="sb-lead-tx">
        <p className="sb-eyebrow">
          <EyebrowText eyebrow={lead.eyebrow} />
        </p>
        <h2 id="start-lead-title" className="sb-lead-title">
          {title}
        </h2>
        <p className="sb-lead-line">{intl.formatMessage(lead.line, bandValues(intl, lead.line))}</p>
        {(lead.cta || lead.alt || (lead.skip && handlers.onSkip)) && (
          <div className="sb-lead-acts">
            {lead.cta && (
              <BlockButton block={lead.block} entry={lead.id} form="lead" cta={lead.cta} handlers={handlers} variant="pill" />
            )}
            {lead.alt?.kind === "action" && (
              <button
                type="button"
                className="sb-lead-skip"
                data-testid="start-lead-alt"
                onClick={() => {
                  handlers.onClick(lead.block, lead.id, "action", "lead");
                  handlers.onAction((lead.alt as Extract<BlockCta, { kind: "action" }>).action);
                }}
              >
                {intl.formatMessage(lead.alt.label)}
              </button>
            )}
            {lead.skip && handlers.onSkip && (
              <button
                type="button"
                className="sb-lead-skip"
                data-testid="start-lead-skip"
                onClick={() => handlers.onSkip!(lead.skip!)}
              >
                {intl.formatMessage({ id: "start.band.setup.skip", defaultMessage: "Skip" })}
              </button>
            )}
          </div>
        )}
      </div>
      <span ref={setPauseHost} className="sb-lead-pause" data-x={lead.dismissKey ? "" : undefined} />
      {lead.dismissKey && (
        <span className="sb-lead-x">
          <HideX onHide={() => onHide(lead.dismissKey!, lead.block, lead.id, "lead")} />
        </span>
      )}
    </article>
  );
}

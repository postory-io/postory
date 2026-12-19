"use client";

import { X } from "lucide-react";
import { useIntl, type MessageDescriptor } from "react-intl";

import type { BoardForm, Eyebrow } from "./board";
import type { ItemKind } from "./catalog";

/** What the band's view tracking reads off a tile, row or strip (`start_band_viewed`). */
export function viewAttrs(block: string, entry: string, position: number, form: BoardForm) {
  return { "data-view-block": block, "data-view-entry": entry, "data-view-pos": position, "data-view-form": form };
}

/** Each kind's eyebrow when it wears no "New". */
const KIND_LABEL: Record<ItemKind, MessageDescriptor> = {
  setup: { id: "start.band.setup.title", defaultMessage: "Get Postory ready" },
  try: { id: "start.band.try.title", defaultMessage: "Try this" },
  new: { id: "start.band.kind.new", defaultMessage: "In Postory" },
  connect: { id: "start.band.kind.connect", defaultMessage: "Your channels" },
  ai: { id: "start.band.kind.ai", defaultMessage: "AI agents" },
  news: { id: "start.band.kind.news", defaultMessage: "News" },
};

/** The "New" pill. */
export function NewTag() {
  const intl = useIntl();
  return <span className="sb-tag">{intl.formatMessage({ id: "start.band.spot.tag", defaultMessage: "New" })}</span>;
}

/** A tile's small label: "Next step · 1 of 3 done", the "New" pill, its own label, or its kind. */
export function EyebrowText({ eyebrow }: { eyebrow: Eyebrow }) {
  const intl = useIntl();
  if (eyebrow === "pill") return <NewTag />;
  if (typeof eyebrow === "object" && "label" in eyebrow) return <span>{intl.formatMessage(eyebrow.label)}</span>;
  if (typeof eyebrow === "object") {
    return (
      <span>
        {intl.formatMessage(
          { id: "start.band.lead.step", defaultMessage: "Next step · {count}" },
          {
            count: intl.formatMessage(
              { id: "start.band.setup.count", defaultMessage: "{done} of {total} done" },
              { done: eyebrow.done, total: eyebrow.total },
            ),
          },
        )}
      </span>
    );
  }
  return <span>{intl.formatMessage(KIND_LABEL[eyebrow])}</span>;
}

/** The one round Hide, top right: the lead's, the list panel's, a small tile's (`small`). */
export function HideX({
  onHide,
  small = false,
  testId = "start-board-hide",
}: {
  onHide: () => void;
  small?: boolean;
  testId?: string;
}) {
  const intl = useIntl();
  const label = intl.formatMessage({ id: "start.band.setup.hide", defaultMessage: "Hide" });
  return (
    <button
      type="button"
      className="sb-x"
      data-size={small ? "s" : undefined}
      onClick={onHide}
      aria-label={label}
      data-testid={testId}
    >
      <X aria-hidden size={small ? 14 : 16} />
    </button>
  );
}

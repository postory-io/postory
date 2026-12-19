"use client";

import { ShieldCheck } from "lucide-react";
import { useIntl } from "react-intl";

import { BlockButton, type BlockHandlers } from "./BlockButton";
import type { Strip } from "./board";
import { viewAttrs } from "./parts";

const ICON = { approval: ShieldCheck } as const;

/** A strip: a slim one-line banner above the board — something waiting — its icon and one link. */
export function StripBlock({ strip, position, handlers }: { strip: Strip; position: number; handlers: BlockHandlers }) {
  const intl = useIntl();
  const Icon = ICON[strip.icon];
  return (
    <aside className="sb-strip" data-testid={`start-strip-${strip.id}`} {...viewAttrs(strip.id, strip.id, position, "strip")}>
      <span className="sb-strip-icon" aria-hidden>
        <Icon size={16} />
      </span>
      <p className="sb-strip-tx">
        <b>{intl.formatMessage(strip.title)}</b>
      </p>
      <BlockButton block={strip.id} entry={strip.id} form="strip" cta={strip.cta} handlers={handlers} />
    </aside>
  );
}

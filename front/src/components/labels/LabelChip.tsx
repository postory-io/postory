"use client";
import type { CSSProperties } from "react";
import { cn } from "@/lib/utils";
import type { PostLabel } from "@/types/postLabel";
import { Hint } from "@/components/ui/tooltip";

/**
 * A label's colour is a palette token (`models/post_label.LABEL_COLORS`). The
 * pale surface tints would vanish as a dot on cream, so their dot takes the
 * tint's own foreground; every other token is its own colour.
 */
export function labelDotColor(color: string): string {
  return color.startsWith("surface-") ? `var(--${color}-foreground)` : `var(--${color})`;
}

/** The coloured dot alone — a compact card's only room for a label. */
export function LabelDot({ label, className }: { label: PostLabel; className?: string }) {
  const style: CSSProperties = { backgroundColor: labelDotColor(label.color) };
  return (
    <i
      aria-hidden
      data-testid="label-dot"
      className={cn("inline-block size-1.5 shrink-0 rounded-full", className)}
      style={style}
    />
  );
}

/**
 * A label as a card shows it: dot + name in the meta text's mono caps, on the
 * card's own surface (no fill), so a card of several labels stays quiet.
 */
export function LabelChip({ label, className }: { label: PostLabel; className?: string }) {
  return (
    <span
      data-testid="label-chip"
      className={cn(
        "inline-flex min-w-0 max-w-[9rem] items-center gap-1 rounded-lg border border-line2 px-1 py-px text-[10.5px] leading-tight text-foreground-tertiary",
        className,
      )}
    >
      <LabelDot label={label} />
      <Hint content={label.name} clipped tapToOpen={false}>
        <span className="truncate">{label.name}</span>
      </Hint>
    </span>
  );
}

"use client";

import { cn } from "@/lib/utils";

import { CARD_HEADER, CARD_TITLE, HAIRLINE, HOME_CARD, splitLeadFigure } from "./cardStyles";

/** A translated count line with its opening number in medium foreground ("**3** drafts waiting"). */
export function LeadFigure({ text, className }: { text: string; className?: string }) {
  const parts = splitLeadFigure(text);
  if (!parts) return <>{text}</>;
  return (
    <>
      <span className={cn("font-medium tabular-nums text-foreground", className)}>{parts[0]}</span>
      {parts[1]}
    </>
  );
}

interface StatCardProps {
  title: React.ReactNode;
  /** Muted text or a quiet link opposite the title. */
  headerRight?: React.ReactNode;
  /** List cards sit closer to their header (`pb-2`); the rest breathe (`pb-3`). */
  tightHeader?: boolean;
  /** A hairline-topped strip under the body — quiet links ("3 drafts waiting"). */
  footer?: React.ReactNode;
  className?: string;
  children?: React.ReactNode;
  "data-testid"?: string;
  /** The card's worst state, for a card that dresses itself by it (Needs attention). */
  "data-tone"?: string;
}

/**
 * The frame every stat card (Home, Analytics) uses: a 14px title row, the body, an optional
 * footer strip. Blocks own their content, padding and empty line; the frame
 * owns only the edge, so every card reads as one family.
 */
export function StatCard({
  title,
  headerRight,
  tightHeader,
  footer,
  className,
  children,
  "data-testid": testId,
  "data-tone": tone,
}: StatCardProps) {
  return (
    <section data-testid={testId} data-tone={tone} className={cn("relative flex min-w-0 flex-col", HOME_CARD, className)}>
      <header className={cn(CARD_HEADER, tightHeader ? "pb-2" : "pb-3")}>
        <h2 className={cn(CARD_TITLE, "min-w-0")}>{title}</h2>
        {headerRight && <div className="flex shrink-0 items-center">{headerRight}</div>}
      </header>
      <div className="min-w-0 flex-1">{children}</div>
      {footer && (
        <div className={cn("flex flex-wrap items-center gap-x-5 gap-y-1.5 border-t px-5 py-3", HAIRLINE)}>{footer}</div>
      )}
    </section>
  );
}

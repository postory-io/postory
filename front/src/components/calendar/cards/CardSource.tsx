"use client";
import type { ReactNode } from "react";
import { useIntl } from "react-intl";
import { LogoMark } from "@/components/Logo";
import { LabelDot } from "@/components/labels/LabelChip";
import { useLiveLabels } from "@/components/labels/usePostLabels";
import { AiClientLogo } from "@/components/mcp/AiClientLogo";
import { BRANDS } from "@/components/mcp/aiClientBrands";
import { cn } from "@/lib/utils";
import type { CalendarPostItem } from "@/types/calendar";
import type { PostLabel } from "@/types/postLabel";
import { Hint } from "@/components/ui/tooltip";
import { resolvePostSource, type PostSource } from "./postSource";

type SourceFields = Pick<CalendarPostItem, "createdVia" | "clientKind" | "clientLabel">;

/**
 * The source's glyph in the ink it sits on: Postory's P (its agent and the
 * user's own posts), an AI app's own mark (its tile where the brand has no
 * bare mark), or the API, RSS or Repeat icon.
 */
function SourceGlyph({ source, size }: { source: PostSource; size: number }) {
  if (source.kind === "agent" || source.kind === "manual") {
    return <LogoMark className={cn("shrink-0 bg-current", size >= 12 ? "h-[13px] w-[9px]" : "h-[10px] w-[7px]")} />;
  }
  if (source.kind === "ai_app" && source.brandKey) {
    const Icon = BRANDS[source.brandKey].Icon;
    if (!Icon) return <AiClientLogo brandKey={source.brandKey} size="xs" />;
    return <Icon aria-hidden className="shrink-0" style={{ width: size, height: size }} />;
  }
  return <>{source.icon}</>;
}

/** The labels as dots, their names on hover; a tag edited in this page as it is now. */
export function CardLabelDots({ labels: read, testId, className }: { labels: PostLabel[]; testId: string; className?: string }) {
  const labels = useLiveLabels(read);
  if (labels.length === 0) return null;
  const names = labels.map((l) => l.name).join(", ");
  return (
    <Hint content={names} tapToOpen={false}>
      <span data-testid={testId} aria-label={names} role="img" className={cn("inline-flex shrink-0 items-center gap-0.5", className)}>
        {labels.slice(0, 4).map((l) => (
          <LabelDot key={l.id} label={l} className="size-2 ring-1 ring-current/40" />
        ))}
      </span>
    </Hint>
  );
}

/**
 * A card's slim header: who wrote
 * the post — "Agent" on lime with its P, an AI app in its brand
 * colour with its mark, API, RSS and Repeat on calm pastels, and "You"
 * with the P on a near-white for the user's own posts — its exact
 * client on hover; the labels as dots at its right, then `end` (the card's
 * menu). The source comes from the row's fields alone (`resolvePostSource`).
 */
export function CardSourceHeader({
  item,
  end,
  className,
}: {
  item: SourceFields & { labels?: PostLabel[] | null };
  end?: ReactNode;
  className?: string;
}) {
  const intl = useIntl();
  const source = resolvePostSource(item, intl, { iconSize: "size-3" });
  const labels = item.labels ?? [];
  if (!source) return null;
  return (
    <div
      data-testid="card-source"
      data-source={source.kind}
      className={cn(
        "relative flex h-6 shrink-0 items-center gap-1.5 overflow-hidden whitespace-nowrap px-2 text-[11.5px] font-semibold leading-none",
        className,
      )}
      style={source.tint}
    >
      <Hint content={source.full} tapToOpen={false}>
        <span data-testid="card-source-name" aria-label={source.full} className="inline-flex min-w-0 items-center gap-1.5">
          <SourceGlyph source={source} size={12} />
          <span aria-hidden className="min-w-0 truncate">
            {source.short}
          </span>
        </span>
      </Hint>
      <span className="ml-auto inline-flex shrink-0 items-center gap-1">
        <CardLabelDots labels={labels} testId="card-source-labels" />
        {end}
      </span>
    </div>
  );
}

/**
 * The source as a small tile in its header colours, its exact client on
 * hover: a compact row's lead, the posts list's and the peek's mark.
 */
export function CardSourceMark({ item, size = 16, className }: { item: SourceFields; size?: number; className?: string }) {
  const intl = useIntl();
  const source = resolvePostSource(item, intl, { iconSize: "size-2.5" });
  if (!source) return null;
  return (
    <Hint content={source.full} tapToOpen={false}>
      <span
        data-testid="card-source-mark"
        data-source={source.kind}
        aria-label={source.full}
        role="img"
        className={cn("inline-grid shrink-0 place-items-center rounded-[5px] [&_[data-testid=ai-client-logo]]:scale-90", className)}
        style={{ ...source.tint, width: size, height: size }}
      >
        <SourceGlyph source={source} size={Math.round(size * 0.62)} />
      </span>
    </Hint>
  );
}

/**
 * The source as a named pill in its header colours — "You",
 * "Agent", "Claude Code", "ChatGPT", "Codex", "API key · n8n", RSS,
 * Repeat — with its mark: a posts-list card's lead (who wrote
 * it is a label with the logo, apart from the networks, which the avatars carry).
 */
export function CardSourceChip({ item, muted = false, className }: {
  item: SourceFields;
  /**
   * Quiet: the mark and the name in the card's dim ink, no brand fill, and
   * nothing for the user's own posts — the list card's preview, where the
   * status leads.
   */
  muted?: boolean;
  className?: string;
}) {
  const intl = useIntl();
  const source = resolvePostSource(item, intl, { iconSize: "size-3" });
  if (!source || (muted && source.kind === "manual")) return null;
  const name = source.kind === "api" ? source.full : source.short;
  if (muted) {
    return (
      <Hint content={source.full} tapToOpen={false}>
        <span
          data-testid="card-source-chip"
          data-source={source.kind}
          aria-label={source.full}
          className={cn("inline-flex h-6 min-w-0 shrink items-center gap-1.5 text-[12px] font-medium leading-none whitespace-nowrap text-dim", className)}
        >
          <SourceGlyph source={source} size={12} />
          <span aria-hidden className="min-w-0 truncate">
            {name}
          </span>
        </span>
      </Hint>
    );
  }
  return (
    <Hint content={source.full} tapToOpen={false}>
      <span
        data-testid="card-source-chip"
        data-source={source.kind}
        aria-label={source.full}
        className={cn(
          "inline-flex h-6 min-w-0 shrink items-center gap-1.5 rounded-full px-2.5 text-[12px] font-semibold leading-none whitespace-nowrap",
          className,
        )}
        style={source.tint}
      >
        <SourceGlyph source={source} size={12} />
        <span aria-hidden className="min-w-0 truncate">
          {name}
        </span>
      </span>
    </Hint>
  );
}

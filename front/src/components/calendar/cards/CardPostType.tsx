"use client";
import { useIntl } from "react-intl";
import { postTypeLabel } from "@/components/post/postTypeIssues";
import { useNetworks } from "@/contexts/NetworksContext";
import { postTypes, previewLook } from "@/lib/networkLimits";
import { cn } from "@/lib/utils";
import type { CalendarPostItem } from "@/types/calendar";

/**
 * How a card draws its post by the catalog, as the composer previewed it:
 * `mediaFirst` where the network leads with media (`preview_layout`
 * `media_first`, Instagram), the name of a post type other than the
 * network's plain first one (a Reel, a Story, a Carousel) for the card's badge,
 * and `fallbackText` — what a post with no text reads as: its settings title
 * (a YouTube video's), else the name of a kind that needs media ("Video").
 */
export function useCardPostType(item: CalendarPostItem): { mediaFirst: boolean; typeName: string | null; fallbackText: string | null } {
  const intl = useIntl();
  // Re-render once the catalog lands: it decides both.
  useNetworks();
  const platform = item.socialConnectionPlatform;
  const kinds = postTypes(platform);
  const kind = item.postType ? kinds.find((k) => k.id === item.postType) : undefined;
  const named = kind ?? (kinds.length === 1 && kinds[0].media_required ? kinds[0] : undefined);
  return {
    mediaFirst: previewLook(platform) === "media_first",
    typeName: kind && platform && kind.id !== kinds[0]?.id ? postTypeLabel(intl, platform, kind) : null,
    fallbackText: item.title || (named && platform ? postTypeLabel(intl, platform, named) : null),
  };
}

/** The post type's word on a card ("Reel"), beside its time or avatars. */
export function CardPostTypeBadge({ name, className }: { name: string | null; className?: string }) {
  if (!name) return null;
  return (
    <span
      data-testid="card-post-type"
      className={cn("shrink-0 rounded bg-mass px-1 text-[10px] font-semibold leading-[15px] text-dim", className)}
    >
      {name}
    </span>
  );
}

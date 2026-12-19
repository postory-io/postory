"use client";

import { useIntl } from "react-intl";

import { showcaseNetworkPost } from "@/components/landing/showcase/showcaseNetworkPost";
import type { ShowcaseItem as SiteItem } from "@/components/landing/showcase/types";
import { AutoplayVideosContext } from "@/components/post/media/autoplayVideos";
import { NetworkPostCard } from "@/components/post/network-card/NetworkPostCard";
import { PlatformBadge } from "@/components/ui/platform-badge";
import type { ShowcaseItem } from "@/services/showcase";

import { ExampleVideoCard, exampleVideo } from "./ExampleVideoCard";
import type { GalleryCategory, GalleryPlatform } from "./galleryData";
import { GALLERY_PLATFORMS } from "./galleryData";

/** The gallery tab a real example goes under: its videos have their own; a picture or carousel is a media post. */
export function exampleTab(item: ShowcaseItem): "video" | GalleryCategory {
  if (item.kind === "video") return "video";
  if (item.kind === "image" || item.kind === "carousel") return "media";
  if (item.kind === "automation") return "agent";
  return "text";
}

/** Whether the card has something to draw: a network's card, a clip, or an automation's ask and result. */
export function exampleShows(item: ShowcaseItem): boolean {
  if (!item.prompt.trim()) return false;
  if (item.kind === "automation") return !!item.text?.trim() || item.media.length > 0;
  return !!networkPost(item) || !!exampleVideo(item);
}

/** The API's item as the site's cards read it: absent fields as null. */
const asSiteItem = (item: ShowcaseItem): SiteItem => ({
  ...item,
  network: item.network ?? null,
  text: item.text ?? null,
  poster_url: item.poster_url ?? null,
  author: item.author ?? null,
  media: item.media.map((m) => ({ ...m, width: m.width ?? null, height: m.height ?? null, duration_seconds: m.duration_seconds ?? null })),
});

const networkPost = (item: ShowcaseItem) => (item.kind === "automation" ? null : showcaseNetworkPost(asSiteItem(item)));

const isGalleryPlatform = (network: string | null | undefined): network is GalleryPlatform =>
  !!network && (GALLERY_PLATFORMS as readonly string[]).includes(network);

/**
 * One real example the Showcase account made and a curator ticked for the app (the catalog's `app_gallery`,
 * "…"): drawn as
 * its network shows it — a TikTok clip in TikTok's frame, an Instagram one as a reel, playing muted in view;
 * a clip with no network bare; an automation as what was asked and what came of it. Under it its title, marked
 * as made in Postory, and its network; the gallery's drawer carries the prompt.
 */
export function ExampleCard({ item }: { item: ShowcaseItem }) {
  const intl = useIntl();
  const post = networkPost(item);
  if (!post && item.kind === "video") return <ExampleVideoCard item={item} />;
  return (
    <div data-testid="start-gallery-example">
      {post ? (
        <AutoplayVideosContext.Provider value>
          <NetworkPostCard post={post} bleed />
        </AutoplayVideosContext.Provider>
      ) : (
        <div className="px-4 pb-3 pt-4">
          <p className="text-[11px] font-semibold uppercase tracking-[0.06em] text-faint">
            {intl.formatMessage({ id: "start.gallery.tab.agent", defaultMessage: "Agent" })}
          </p>
          <p className="mt-1.5 text-[14px] font-medium leading-snug text-ink">{item.prompt}</p>
          {item.text ? <p className="mt-3 rounded-[14px] bg-panel px-3 py-2.5 text-[13px] leading-snug text-dim">{item.text}</p> : null}
        </div>
      )}
      <div className="flex items-center gap-2 border-t border-line2/70 px-4 py-2.5 text-[12px] text-dim">
        <span className="truncate font-medium text-ink">{item.title}</span>
        {isGalleryPlatform(item.network) ? (
          <span className="ml-auto flex shrink-0 items-center">
            <PlatformBadge platform={item.network} size={18} />
          </span>
        ) : null}
      </div>
    </div>
  );
}

import { isCardPlatform, type NetworkPost } from "@/components/post/network-card/types";
import type { NetworkPostType } from "@/lib/networkLimits";
import type { PostMedia } from "@/types/post";

import { avatarSrc, boardImageSrc, threadParts } from "./showcaseFormat";
import type { ShowcaseItem, ShowcaseMedia } from "./types";

/* The site's and the app's example post, built apart from the site's card (ShowcaseCard) so the app's gallery reads
   it without the site's English-only parts. */

/** An example with no author of its own: Postory's own name, @postory and mark, with each network's check*/
const POSTORY = { name: "Postory", handle: "postory", avatarUrl: "/web-app-manifest-192x192.png", verified: "blue" } as const;

/** A picture is drawn resized through the optimizer (the original stays its id); a video keeps its own URL. */
const asPostMedia = (m: ShowcaseMedia, position: number): PostMedia => ({
  id: `${m.url}#${position}`,
  publicUrl: boardImageSrc(m),
  mediaType: m.media_type,
  mimeType: m.mime_type,
  fileSize: 0,
  fileName: "",
  status: "uploaded",
  position,
  uploadedAt: null,
  expiresAt: null,
  width: m.width ?? undefined,
  height: m.height ?? undefined,
  durationSeconds: m.duration_seconds ?? undefined,
});

/** An Instagram video example is a reel: its 9:16 frame on black, the caption under it. The site loads no network
 *  catalogue, so the card gets the one field set it reads. */
const REEL: NetworkPostType = {
  id: "reel", label: "Reel", frame: "vertical", caption: true, comments: true,
  min_items: 1, max_items: 1, media_kinds: ["video"], media_required: true,
};

/** An example post as the network cards' model (`NetworkPostCard`): no counts, no age — nothing invented. */
export function showcaseNetworkPost(item: ShowcaseItem): NetworkPost | null {
  if (!item.network || !isCardPlatform(item.network)) return null;
  let parts = threadParts(item);
  const media = item.media.map(asPostMedia);
  const video = item.kind === "video";
  // A YouTube video's first line is its title (the Short shows it over the clip), the rest its description.
  let settings: Record<string, unknown> | null = null;
  if (item.network === "youtube" && parts[0]) {
    const [title, ...rest] = parts[0].split(/\n\s*\n/);
    settings = { title: title.trim() };
    parts = [rest.join("\n\n").trim(), ...parts.slice(1)];
  }
  return {
    platform: item.network,
    postType: video && item.network === "instagram" ? REEL : null,
    settings,
    author: item.author
      ? {
          name: item.author.name,
          handle: item.author.handle,
          avatarUrl: item.author.avatar_url ? avatarSrc(item.author.avatar_url) : null,
          // X: the blue check, as most of its creators carry.
          verified: item.network === "x" ? "blue" : null,
        }
      : { ...POSTORY },
    parts: (parts.length ? parts : [""]).map((content, index) => ({
      content,
      media: index === 0 ? media : [],
      kind: "thread" as const,
    })),
    link: null,
    stats: null,
    time: null,
    follow: false,
  };
}

"use client";

import Image from "next/image";
import { createElement } from "react";
import { Camera, FileText, ImageIcon, Lightbulb, Link2, NotebookPen, Play, Video, type LucideIcon } from "lucide-react";
import { useIntl, type IntlShape } from "react-intl";

import { PlatformBadge } from "@/components/ui/platform-badge";
import { NetworkPostCard } from "@/components/post/network-card/NetworkPostCard";
import type { NetworkPost } from "@/components/post/network-card/types";
import type { PostMedia } from "@/types/post";

import { PLATFORM_LABEL, type GalleryPost, type GallerySource } from "./galleryData";

type Picture = NonNullable<GalleryPost["image"]>;

/** A gallery picture as a post's attachment, its size known (no measuring). */
const asMedia = (picture: Picture, position: number): PostMedia => ({
  id: picture.src,
  publicUrl: picture.src,
  mediaType: "image",
  mimeType: "image/webp",
  fileSize: 0,
  fileName: "",
  status: "uploaded",
  position,
  uploadedAt: null,
  expiresAt: null,
  width: picture.width,
  height: picture.height,
});

const ago = (intl: IntlShape, hours: number) =>
  intl.formatNumber(hours, { style: "unit", unit: "hour", unitDisplay: "narrow" });

/**
 * An example post as the network cards' model: its invented author, its text (a
 * thread's first part ends with "1/4", as its author wrote it), its pictures or
 * its link card (the picture is the page's), its demo counts and age.
 */
export function galleryNetworkPost(intl: IntlShape, post: GalleryPost): NetworkPost {
  const text = intl.formatMessage(post.text);
  const media = post.link ? [] : post.slides ? post.slides.map(asMedia) : post.image ? [asMedia(post.image, 0)] : [];
  return {
    platform: post.platform,
    author: {
      name: post.author.name,
      handle: post.author.handle,
      avatarUrl: post.author.avatar ?? null,
      headline: post.author.headline ? intl.formatMessage(post.author.headline) : null,
      brand: post.author.brand,
    },
    parts: [{ content: post.part ? `${text} ${post.part}` : text, media, kind: "thread" }],
    link: post.link ? { domain: post.link.domain, title: intl.formatMessage(post.link.title), image: post.image?.src ?? null } : null,
    stats: post.stats,
    time: ago(intl, post.ageHours),
    sound: post.sound ?? null,
    // Someone else's post in the feed: LinkedIn's Follow, TikTok's follow +.
    follow: true,
  };
}

const SOURCE_ICON: Record<GallerySource, LucideIcon> = {
  topic: Lightbulb,
  video: Play,
  draft: FileText,
  notes: NotebookPen,
  link: Link2,
  image: ImageIcon,
  photo: Camera,
  clip: Video,
};

/**
 * Under the post: where it came from (a topic, a video with its frame and length,
 * notes, a link, an image…) and, on the right, the network it is drawn for — a real
 * post carries no network mark in its header, so the card says it here.
 */
function SourceChip({ post }: { post: GalleryPost }) {
  const intl = useIntl();
  const label = sourceLabel(intl, post.source);
  return (
    <div className="flex items-center gap-2 border-t border-line2/70 px-4 py-2.5 text-[12px] text-dim">
      {post.video ? (
        <span className="relative h-6 w-10 shrink-0 overflow-hidden rounded-[6px]">
          <Image src={post.video.thumb.src} alt="" fill sizes="40px" className="object-cover" />
          <span className="absolute inset-0 flex items-center justify-center bg-black/25">
            <Play aria-hidden className="size-3 fill-white text-white" />
          </span>
        </span>
      ) : (
        createElement(SOURCE_ICON[post.source], { className: "size-3.5 shrink-0 text-faint", "aria-hidden": true })
      )}
      <span className="truncate">{label}</span>
      {post.video && <span className="shrink-0 tabular-nums text-faint">· {post.video.length}</span>}
      <span className="ml-auto flex shrink-0 items-center" data-testid="start-gallery-network">
        <PlatformBadge platform={post.platform} size={18} />
        <span className="sr-only">
          {intl.formatMessage(
            { id: "start.gallery.on_network", defaultMessage: "Posted on {network}" },
            { network: PLATFORM_LABEL[post.platform] },
          )}
        </span>
      </span>
    </div>
  );
}

function sourceLabel(intl: IntlShape, source: GallerySource): string {
  switch (source) {
    case "topic":
      return intl.formatMessage({ id: "start.gallery.from.topic", defaultMessage: "From a topic" });
    case "video":
      return intl.formatMessage({ id: "start.gallery.from.video", defaultMessage: "From a YouTube video" });
    case "draft":
      return intl.formatMessage({ id: "start.gallery.from.draft", defaultMessage: "From your draft" });
    case "notes":
      return intl.formatMessage({ id: "start.gallery.from.notes", defaultMessage: "From your notes" });
    case "link":
      return intl.formatMessage({ id: "start.gallery.from.link", defaultMessage: "From a link" });
    case "image":
      return intl.formatMessage({ id: "start.gallery.from.image", defaultMessage: "AI image in one click" });
    case "photo":
      return intl.formatMessage({ id: "start.gallery.from.photo", defaultMessage: "From your photo" });
    case "clip":
      return intl.formatMessage({ id: "start.gallery.from.clip", defaultMessage: "From your video" });
  }
}

/** One example post drawn by its network's card, with where it came from (and the network) underneath. */
export function GalleryPostCard({ post }: { post: GalleryPost }) {
  const intl = useIntl();
  return (
    <>
      <NetworkPostCard post={galleryNetworkPost(intl, post)} bleed />
      <SourceChip post={post} />
    </>
  );
}

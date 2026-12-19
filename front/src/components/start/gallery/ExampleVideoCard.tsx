"use client";

import { useEffect, useRef } from "react";

import type { ShowcaseItem, ShowcaseMedia } from "@/services/showcase";

/** A catalog example's clip, when it has one: the Videos tab shows only these. */
export const exampleVideo = (item: ShowcaseItem): ShowcaseMedia | undefined =>
  item.media.find((m) => m.media_type === "video");

/**
 * One real video from the Showcase catalog (the site's examples): its first frame
 * (or poster) until it is in view, then playing muted and looping like a feed; paused off screen
 * and never playing under reduced motion. Its title under it; the gallery's drawer carries the prompt.
 */
export function ExampleVideoCard({ item }: { item: ShowcaseItem }) {
  const video = useRef<HTMLVideoElement>(null);
  const clip = exampleVideo(item);

  useEffect(() => {
    const v = video.current;
    if (!v || typeof IntersectionObserver === "undefined") return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) v.play().catch(() => {});
        else v.pause();
      },
      { threshold: 0.5 },
    );
    observer.observe(v);
    return () => observer.disconnect();
  }, []);

  if (!clip) return null;
  const ratio = clip.width && clip.height ? `${clip.width} / ${clip.height}` : "9 / 16";
  return (
    <div>
      <div className="relative max-h-[560px] w-full overflow-hidden bg-[#141413]" style={{ aspectRatio: ratio }}>
        <video
          ref={video}
          muted
          loop
          playsInline
          preload="metadata"
          poster={item.poster_url ?? undefined}
          aria-label={item.title}
          className="block size-full object-cover"
        >
          <source src={item.poster_url ? clip.url : `${clip.url}#t=0.1`} type={clip.mime_type} />
        </video>
      </div>
      <p className="px-4 pb-4 pt-3 text-[13.5px] font-semibold leading-snug text-ink">{item.title}</p>
    </div>
  );
}

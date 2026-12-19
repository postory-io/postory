"use client";

import { HomeLoop } from "@/components/landing/home/HomeLoop";

import { loopRatio, type BandLoop as BandLoopName, type BandMedia } from "./bandMedia";

/**
 * The lead tile's loop: the landing's own loop player (`HomeLoop`: nothing
 * fetched until near, plays only while on screen, the poster alone under
 * reduced motion) on the dark mat, in the frame it was cut for.
 */
export function BandLoop({
  media,
  loop,
  label,
  pauseHost,
}: {
  media: BandMedia;
  loop: BandLoopName;
  label: string;
  /** The tile's own slot for the pause/play disc (`null` until it mounts). */
  pauseHost: HTMLElement | null;
}) {
  return (
    <div data-loop={loop}>
      {/* Right under the composer: its poster comes with the page. The loop is a
          backdrop clipped off the tile's edges under its scrim, so its
          pause/play disc renders in the tile's own chrome (`pauseHost`). */}
      <HomeLoop media={media[loop]} label={label} ratio={loopRatio(loop)} eager pauseHost={pauseHost} />
    </div>
  );
}

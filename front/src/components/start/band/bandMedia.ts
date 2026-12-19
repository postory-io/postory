import type { LoopMedia } from "@/components/landing/home/homeMedia";

/**
 * The landing's loops the start page's band shows (the
 * approved recreated loops, `public/videos/home/`). The `/app` route,
 * a server component, reads them with `homeMedia` (fs, the `?v=` content
 * version) and hands the URLs to the client page: never a fixed URL, since
 * those files are served immutable for a year.
 */
export const BAND_LOOPS = [
  "chatgpt",
  "claude",
  "agent",
  "create",
  "link-thread",
  "bento-calendar",
] as const;

export type BandLoop = (typeof BAND_LOOPS)[number];

export type BandMedia = Record<BandLoop, LoopMedia>;

/**
 * A slot whose loop is not delivered yet shows this still meanwhile: the
 * moment its own files land under `public/videos/home/`, `homeMedia` finds
 * them and they replace it, nothing to change here.
 */
const STAND_IN: Partial<Record<BandLoop, LoopMedia>> = {
  // A YouTube video turned into a thread: Made with Postory's g08.
  "link-thread": { poster: "/images/app/showcase/weeknight-pasta.webp" },
};

/** Each band loop's media, from what `read` (the route's `homeMedia`) finds. */
export function bandMedia(read: (name: BandLoop) => LoopMedia): BandMedia {
  return Object.fromEntries(
    BAND_LOOPS.map((name) => {
      const found = read(name);
      const any = found.poster || found.webm || found.mp4;
      return [name, any ? found : (STAND_IN[name] ?? found)];
    }),
  ) as BandMedia;
}

/** Each loop's poster alone: what the header's Setup popover shows of a step. */
export function bandPosters(media: BandMedia): Partial<Record<BandLoop, string>> {
  return Object.fromEntries(BAND_LOOPS.map((name) => [name, media[name].poster]));
}

/** The frame each loop is cut for: the cards' loops 16:10, the bento stills 4:3. */
export function loopRatio(loop: BandLoop): "16/10" | "4/3" {
  return loop.startsWith("bento-") ? "4/3" : "16/10";
}

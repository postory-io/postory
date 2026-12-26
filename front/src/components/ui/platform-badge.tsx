import { createElement, type CSSProperties, type ReactNode } from "react";

import { Globe } from "lucide-react";
import {
  MdStorefront,
  RiFacebookFill,
  RiLinkedinFill,
  RiPinterestFill,
  RiThreadsFill,
  RiTiktokFill,
  RiTwitterXFill,
  SiMastodon,
  SiSnapchat,
  TbBrandInstagram,
} from "@/components/ui/reactIconsSubset";
import { YouTubeIcon } from "@/components/ui/YouTubeIcon";
import { isKnownPlatform, type PlatformId } from "@/lib/platformNames";
import { cn } from "@/lib/utils";

function Bluesky({ style }: { style: CSSProperties }) {
  // White butterfly from https://bsky.social/about/support/icons.
  return (
    <svg style={style} viewBox="0 0 568 501" fill="currentColor">
      <path d="M123.121 33.6637C188.241 82.5526 258.281 181.681 284 234.873C309.719 181.681 379.759 82.5526 444.879 33.6637C491.866 -1.61183 568 -28.9064 568 57.9464C568 75.2916 558.055 203.659 552.222 224.501C531.947 296.954 458.067 315.434 392.347 304.249C507.222 323.8 536.444 388.56 473.333 453.32C353.473 576.312 301.061 422.461 287.631 383.039C285.169 375.812 284.017 372.431 284 375.306C283.983 372.431 282.831 375.812 280.369 383.039C266.939 422.461 214.527 576.312 94.6667 453.32C31.5556 388.56 60.7778 323.8 175.653 304.249C109.933 315.434 36.0535 296.954 15.7778 224.501C9.94525 203.659 0 75.2916 0 57.9464C0 -28.9064 76.1345 -1.61183 123.121 33.6637Z" />
    </svg>
  );
}

function Telegram({ style }: { style: CSSProperties }) {
  // The paper plane from telegram.org/img/t_logo.svg, centred in the shared disc.
  return (
    <svg style={style} viewBox="22 36 74 63" fill="currentColor">
      <path d="M28.9700376,63.3244248 C47.6273373,55.1957357 60.0684594,49.8368063 66.2934036,47.2476366 C84.0668845,39.855031 87.7600616,38.5708563 90.1672227,38.528 C90.6966555,38.5191258 91.8804274,38.6503351 92.6472251,39.2725385 C93.294694,39.7979149 93.4728387,40.5076237 93.5580865,41.0057381 C93.6433345,41.5038525 93.7494885,42.63857 93.6651041,43.5252052 C92.7019529,53.6451182 88.5344133,78.2034783 86.4142057,89.5379542 C85.5170662,94.3339958 83.750571,95.9420841 82.0403991,96.0994568 C78.3237996,96.4414641 75.5015827,93.6432685 71.9018743,91.2836143 C66.2690414,87.5912212 63.0868492,85.2926952 57.6192095,81.6896017 C51.3004058,77.5256038 55.3966232,75.2369981 58.9976911,71.4967761 C59.9401076,70.5179421 76.3155302,55.6232293 76.6324771,54.2720454 C76.6721165,54.1030573 76.7089039,53.4731496 76.3346867,53.1405352 C75.9604695,52.8079208 75.4081573,52.921662 75.0095933,53.0121213 C74.444641,53.1403447 65.4461175,59.0880351 48.0140228,70.8551922 C45.4598218,72.6091037 43.1463059,73.4636682 41.0734751,73.4188859 C38.7883453,73.3695169 34.3926725,72.1268388 31.1249416,71.0646282 C27.1169366,69.7617838 23.931454,69.0729605 24.208838,66.8603276 C24.3533167,65.7078514 25.9403832,64.5292172 28.9700376,63.3244248 Z" />
    </svg>
  );
}

function Discord({ style }: { style: CSSProperties }) {
  // Clyde from discord.com/branding (simple-icons).
  return (
    <svg style={style} viewBox="0 0 24 24" fill="currentColor">
      <path d="M20.317 4.3698a19.7913 19.7913 0 00-4.8851-1.5152.0741.0741 0 00-.0785.0371c-.211.3753-.4447.8648-.6083 1.2495-1.8447-.2762-3.68-.2762-5.4868 0-.1636-.3933-.4058-.8742-.6177-1.2495a.077.077 0 00-.0785-.037 19.7363 19.7363 0 00-4.8852 1.515.0699.0699 0 00-.0321.0277C.5334 9.0458-.319 13.5799.0992 18.0578a.0824.0824 0 00.0312.0561c2.0528 1.5076 4.0413 2.4228 5.9929 3.0294a.0777.0777 0 00.0842-.0276c.4616-.6304.8731-1.2952 1.226-1.9942a.076.076 0 00-.0416-.1057c-.6528-.2476-1.2743-.5495-1.8722-.8923a.077.077 0 01-.0076-.1277c.1258-.0943.2517-.1923.3718-.2914a.0743.0743 0 01.0776-.0105c3.9278 1.7933 8.18 1.7933 12.0614 0a.0739.0739 0 01.0785.0095c.1202.099.246.1981.3728.2924a.077.077 0 01-.0066.1276 12.2986 12.2986 0 01-1.873.8914.0766.0766 0 00-.0407.1067c.3604.698.7719 1.3628 1.225 1.9932a.076.076 0 00.0842.0286c1.961-.6067 3.9495-1.5219 6.0023-3.0294a.077.077 0 00.0313-.0552c.5004-5.177-.8382-9.6739-3.5485-13.6604a.061.061 0 00-.0312-.0286zM8.02 15.3312c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9555-2.4189 2.157-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.9555 2.4189-2.1569 2.4189zm7.9748 0c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9554-2.4189 2.1569-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.946 2.4189-2.1568 2.4189Z" />
    </svg>
  );
}

// X and Threads: a white mark on black, as their own logos; on the dark theme, where a black disc would vanish, the inverse.
const INK_DISC = "bg-black text-white dark:bg-white dark:text-black dark:ring-1 dark:ring-inset dark:ring-black/15";
const X_BRAND = { icon: RiTwitterXFill, classes: INK_DISC };

type Brand = { icon: (props: { style: CSSProperties }) => ReactNode; classes: string };

/** Each network's mark and colours, one entry per `PLATFORMS` id (`lib/platformNames.ts`): the type makes a new network's entry required here. */
const BRANDS: Record<PlatformId, Brand> = {
  x: X_BRAND,
  "x-premium": X_BRAND,
  threads: { icon: RiThreadsFill, classes: INK_DISC },
  bluesky: { icon: Bluesky, classes: "bg-[#0560FF] text-white" },
  facebook: { icon: RiFacebookFill, classes: "bg-[#0866FF] text-white" },
  linkedin: { icon: RiLinkedinFill, classes: "bg-[#0A66C2] text-white" },
  instagram: {
    icon: TbBrandInstagram,
    classes: "bg-[radial-gradient(circle_at_30%_107%,#fdf497_0%,#fd5949_45%,#d6249f_60%,#285aeb_90%)] text-white",
  },
  telegram: { icon: Telegram, classes: "bg-linear-to-b from-[#2AABEE] to-[#229ED9] text-white" },
  discord: { icon: Discord, classes: "bg-[#5865F2] text-white" },
  youtube: { icon: YouTubeIcon, classes: "bg-[#FF0033] text-white" },
  tiktok: { icon: RiTiktokFill, classes: "bg-black text-white" },
  pinterest: { icon: RiPinterestFill, classes: "bg-[#E60023] text-white" },
  snapchat: { icon: SiSnapchat, classes: "bg-[#FFFC00] text-black" },
  google_business: { icon: MdStorefront, classes: "bg-[#1A73E8] text-white" },
  mastodon: { icon: SiMastodon, classes: "bg-[#6364FF] text-white" },
};

export function hasPlatformBadge(platform: string | null | undefined): platform is PlatformId {
  return isKnownPlatform(platform);
}

/**
 * A network the app has no mark for yet: a plain disc with a globe, so an
 * account of it still reads as "on some network" rather than a bare avatar.
 */
export function NeutralPlatformBadge({ size, iconSize = Math.round(size * 0.6), className }: { size: number; iconSize?: number; className?: string }) {
  return (
    <span
      aria-hidden
      data-platform="unknown"
      className={cn("flex shrink-0 items-center justify-center rounded-full bg-panel text-dim ring-1 ring-line2", className)}
      style={{ width: size, height: size }}
    >
      <Globe style={{ width: iconSize, height: iconSize }} strokeWidth={2} />
    </span>
  );
}

/**
 * YouTube asks that its icon stand at least 12px tall wherever its Data API is in
 * use (developers.google.com/youtube/terms/branding-guidelines). The
 * mark is 14 of the glyph box's 24 units tall, so a 21px glyph is the smallest that
 * passes, and a 24px disc the smallest that holds it. On a smaller badge YouTube's
 * own small-use icon (red, white triangle) stands alone, as Google draws it.
 */
const YOUTUBE_MIN_GLYPH = 21;
const YOUTUBE_MIN_DISC = 24;

function YouTubeSmallBadge({ size, className }: { size: number; className?: string }) {
  return (
    <span
      aria-hidden
      data-platform="youtube"
      className={cn("flex shrink-0 items-center justify-center rounded-[4px]", className)}
      style={{ width: Math.max(size, 18), height: Math.max(size, 12) }}
    >
      <svg viewBox="0 0 17.13 12" style={{ width: 17.13, height: 12 }}>
        <path fill="#FF0033" d="M1.88,11.64c-.74-.2-1.31-.79-1.53-1.51-.35-1.34-.35-4.13-.35-4.13,0,0,0-2.79.35-4.12.21-.74.79-1.31,1.53-1.51,1.33-.36,6.68-.36,6.68-.36,0,0,5.37,0,6.69.36.75.2,1.31.78,1.51,1.51.36,1.33.36,4.12.36,4.12,0,0,0,2.79-.36,4.13-.2.73-.76,1.31-1.51,1.51-1.33.36-6.69.36-6.69.36,0,0-5.36,0-6.68-.36Z" />
        <path fill="#FFFFFF" d="M6.86 8.57 11.3 5.99 6.86 3.43Z" />
      </svg>
    </span>
  );
}

interface PlatformBadgeProps {
  platform: string | null | undefined;
  /** Disc diameter in px. */
  size: number;
  /** Glyph size in px. Defaults to about two-thirds of the disc. */
  iconSize?: number;
  /** Layout classes such as margins and positioning. */
  className?: string;
  /** Optional placeholder for a missing or unknown platform. */
  fallback?: ReactNode;
}

/** The app's brand mark on a round disc, both alone and on a platform avatar. */
export function PlatformBadge({
  platform,
  size,
  iconSize = Math.round(size * 2 / 3),
  className,
  fallback = null,
}: PlatformBadgeProps) {
  if (!hasPlatformBadge(platform)) return fallback;
  const { icon, classes } = BRANDS[platform];
  if (platform === "youtube" && size < YOUTUBE_MIN_DISC) return <YouTubeSmallBadge size={size} className={className} />;
  const glyph = platform === "youtube" ? Math.max(iconSize, YOUTUBE_MIN_GLYPH) : iconSize;

  return (
    <span
      aria-hidden
      data-platform={platform}
      className={cn("flex shrink-0 items-center justify-center rounded-full", className, classes)}
      style={{ width: size, height: size }}
    >
      {createElement<{ style: CSSProperties }>(icon, {
        style: { width: glyph, height: glyph, color: "inherit" },
      })}
    </span>
  );
}

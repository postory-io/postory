/** What a picture or clip is, at a glance beside its number: its quality and its shape. */
export interface MediaSpecs {
  /** A clip's "720p" (its short side), a picture's "2K" (its long side, as image models name their tiers). */
  quality: string | null;
  /** "16:9", "9:16", "1:1"…: the nearest common shape; none when it is none of them. */
  aspect: string | null;
}

const ASPECTS = ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "4:5", "5:4", "21:9", "9:21"];
const VIDEO_LINES = [360, 480, 540, 720, 1080, 1440, 2160];

function nearestAspect(width: number, height: number): string | null {
  const ratio = width / height;
  let best: string | null = null;
  let gap = 0.03;
  for (const aspect of ASPECTS) {
    const [w, h] = aspect.split(":").map(Number);
    const off = Math.abs(Math.log(ratio / (w / h)));
    if (off < gap) { best = aspect; gap = off; }
  }
  return best;
}

function videoQuality(width: number, height: number): string {
  const short = Math.min(width, height);
  const line = VIDEO_LINES.reduce((a, b) => (Math.abs(b - short) < Math.abs(a - short) ? b : a));
  const p = Math.abs(line - short) / line < 0.08 ? line : short;
  return p === 2160 ? "4K" : `${p}p`;
}

function photoQuality(width: number, height: number): string {
  const long = Math.max(width, height);
  return long >= 3200 ? "4K" : long >= 1600 ? "2K" : "1K";
}

const SHAPE = /^\d+:\d+$/;

/**
 * From the file's own size when known, else from what its card asked for (`resolution` "720p" / "2K", `aspect`
 * "16:9"; "match" and "auto" say no shape).
 */
export function mediaSpecs({ width, height, video, resolution, aspect }: {
  width?: number | null;
  height?: number | null;
  video?: boolean;
  resolution?: string | null;
  aspect?: string | null;
}): MediaSpecs {
  if (width && height && width > 0 && height > 0) {
    return { quality: video ? videoQuality(width, height) : photoQuality(width, height), aspect: nearestAspect(width, height) };
  }
  return { quality: resolution?.trim() || null, aspect: aspect && SHAPE.test(aspect) ? aspect : null };
}

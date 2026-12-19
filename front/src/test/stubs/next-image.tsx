/**
 * Stub for `next/image` — renders a plain <img> and drops the Next-only props
 * so React does not warn about unknown DOM attributes. Aliased in
 * vitest.config.ts.
 */
import type { ImgHTMLAttributes } from "react";

type NextImageProps = ImgHTMLAttributes<HTMLImageElement> & {
  src: string | { src: string };
  alt?: string;
  fill?: boolean;
  priority?: boolean;
  preload?: boolean;
  quality?: number;
  placeholder?: string;
  blurDataURL?: string;
  unoptimized?: boolean;
  loader?: unknown;
  onLoadingComplete?: unknown;
  overrideSrc?: string;
};

/** Props next/image consumes itself — invalid as DOM attributes on <img>. */
const NEXT_ONLY_PROPS = new Set([
  "src",
  "alt",
  "fill",
  "priority",
  "preload",
  "quality",
  "placeholder",
  "blurDataURL",
  "unoptimized",
  "loader",
  "onLoadingComplete",
  "overrideSrc",
]);

export default function NextImage(props: NextImageProps) {
  const { src, alt = "" } = props;
  const rest: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(props)) {
    if (!NEXT_ONLY_PROPS.has(key)) rest[key] = value;
  }
  const resolved = typeof src === "string" ? src : src?.src;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={resolved} alt={alt} {...(rest as ImgHTMLAttributes<HTMLImageElement>)} />;
}

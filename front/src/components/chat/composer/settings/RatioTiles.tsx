"use client";

import { SegmentGroup, type SegmentColumns, type SegmentOption } from "./SegmentGroup";

export interface RatioOption extends Omit<SegmentOption, "icon"> {
  /** The shape drawn above the label, width:height ([16, 9]); null draws the "auto" frame. */
  ratio: [number, number] | null;
}

export interface RatioTilesProps {
  options: RatioOption[];
  value: string | null;
  onChange: (value: string) => void;
  "aria-label"?: string;
  disabled?: boolean;
  columns?: SegmentColumns;
  className?: string;
  "data-testid"?: string;
}

const BOX = 18;

/** A small outline of the ratio inside an 18px box; `null` is the auto frame (corner marks). */
export function RatioShape({ ratio, className }: { ratio: [number, number] | null; className?: string }) {
  if (!ratio) {
    return (
      <svg width={BOX} height={BOX} viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth={1.5} className={className} aria-hidden>
        <rect x="2" y="2" width="14" height="14" />
        <path d="M5 8V5h3M13 10v3h-3" />
      </svg>
    );
  }
  const [w, h] = ratio;
  const scale = 15 / Math.max(w, h);
  const width = Math.max(4, w * scale);
  const height = Math.max(4, h * scale);
  return (
    <svg width={BOX} height={BOX} viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth={1.5} className={className} aria-hidden>
      <rect x={(BOX - width) / 2} y={(BOX - height) / 2} width={width} height={height} />
    </svg>
  );
}

/** Aspect ratios as icon tiles: the shape above its label, on the segmented track. */
export function RatioTiles({ options, className, ...rest }: RatioTilesProps) {
  const tiles = options.map<SegmentOption>(({ ratio, ...option }) => ({
    ...option,
    icon: <RatioShape ratio={ratio} />,
  }));
  return <SegmentGroup {...rest} options={tiles} variant="tile" className={className} />;
}

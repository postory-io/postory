"use client";

import { useId } from "react";

const WIDTH = 600;
const HEIGHT = 80;
/** Headroom so the peak's 2px stroke is never clipped by the viewBox. */
const TOP = 6;
/** A zero day sits this far above the bottom edge. */
const FLOOR = 8;

/**
 * Daily values as a smooth clay area, drawn as inline SVG — recharts is far
 * too heavy for one stroke. Each segment is a cubic with flat tangents at the
 * data points, so the curve never overshoots a day's real value. Scales to its
 * container's width; decorative, so the figures beside it carry the meaning
 * for screen readers.
 */
export function Sparkline({
  values,
  className,
  strokeWidth = 2,
  top = TOP,
  floor = FLOOR,
  ceiling,
  style,
  testId = "home-sparkline",
}: {
  values: number[];
  className?: string;
  strokeWidth?: number;
  /** Headroom above the peak and the zero line's lift, in viewBox units (80 high). */
  top?: number;
  floor?: number;
  /** The value the top of the chart stands for, when an axis rounds it above the peak. */
  ceiling?: number;
  style?: React.CSSProperties;
  testId?: string;
}) {
  const rawId = useId();
  if (values.length < 2) return null;
  const gradientId = `spark-${rawId.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  // Zero-based, so a quiet day reads as quiet rather than as the floor of the
  // chart; the floor sits a little above the edge so the area never vanishes.
  const max = Math.max(...values, 0, ceiling ?? 0);
  const step = WIDTH / (values.length - 1);
  const points = values.map((v, i) => ({
    x: i * step,
    y: max <= 0 ? HEIGHT - floor : top + (1 - Math.max(0, v) / max) * (HEIGHT - top - floor),
  }));
  const f = (n: number) => n.toFixed(1);
  let line = `M${f(points[0].x)},${f(points[0].y)}`;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1];
    const b = points[i];
    const mid = (b.x - a.x) / 2;
    line += ` C${f(a.x + mid)},${f(a.y)} ${f(b.x - mid)},${f(b.y)} ${f(b.x)},${f(b.y)}`;
  }
  const area = `${line} L${WIDTH},${HEIGHT} L0,${HEIGHT} Z`;

  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      preserveAspectRatio="none"
      aria-hidden
      className={className}
      style={style}
      data-testid={testId}
    >
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--spot)" stopOpacity={0.1} />
          <stop offset="1" stopColor="var(--spot)" stopOpacity={0.1} />
        </linearGradient>
      </defs>
      <path d={area} fill={`url(#${gradientId})`} />
      <path
        d={line}
        fill="none"
        stroke="var(--spot-text)"
        strokeWidth={strokeWidth}
        strokeLinejoin="miter"
        strokeLinecap="square"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

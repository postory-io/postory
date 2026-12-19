"use client";

import type { CSSProperties } from "react";

import { PendingGradient } from "./PendingGradient";

/** "4:5" → 0.8 (width / height); anything else (none, "match") → square. */
export function aspectRatio(aspect: string | null | undefined): number {
  const match = /^(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)$/.exec(aspect ?? "");
  if (!match) return 1;
  const ratio = Number(match[1]) / Number(match[2]);
  return ratio > 0 && Number.isFinite(ratio) ? Math.min(Math.max(ratio, 0.5), 2) : 1;
}

/**
 * The width (css px) a chat picture or clip of this shape takes, drawing and made alike: at most 600 wide or 520 tall —
 * the chat column's media, never a thumbnail ("…"; was 380 × 460,
 * the video 368 wide whatever its shape). CSS caps it at the column on a phone.
 */
export function imageBoxWidth(ratio: number): number {
  return Math.round(Math.min(600, 520 * ratio));
}

/**
 * An image being drawn: the same flowing gradient as a video being made (PendingGradient, teal and lime), in the
 * image's own shape so nothing jumps when the picture lands.
 */
export function ImageDrawing({ aspect, className, style }: { aspect?: string | null; className?: string; style?: CSSProperties }) {
  return (
    <PendingGradient
      testId="image-drawing"
      className={`block rounded-xl ${className ?? ""}`}
      style={{ aspectRatio: String(aspectRatio(aspect)), ...style }}
    />
  );
}

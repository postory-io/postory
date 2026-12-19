import type { CSSProperties } from "react";

/**
 * The chat video's stage: the full width of the chat column, the clip's own shape inside it at most
 * `min(70vh, 600px)` tall — a clip too tall for that stands pillarboxed in the stage (the making frame
 * and the made clip share it, so nothing jumps when it lands).
 */
export const VIDEO_STAGE_CLASS = "w-full max-h-[min(70vh,600px)]";

/** The stage's shape (width / height of the clip). */
export function videoStageStyle(ratio: number): CSSProperties {
  return { aspectRatio: String(ratio) };
}

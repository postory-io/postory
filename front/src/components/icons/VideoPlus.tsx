import { createLucideIcon } from "lucide-react"

/**
 * Lucide has an image with a plus (ImagePlus) but no video one: the same frame and plus with a play mark inside, so
 * "Add to post" reads alike for a photo and a video ("…").
 */
export const VideoPlus = createLucideIcon("video-plus", [
  ["path", { d: "M16 5h6", key: "vp-h" }],
  ["path", { d: "M19 2v6", key: "vp-v" }],
  ["path", { d: "M21 11.5V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7.5", key: "vp-frame" }],
  ["path", { d: "M9 9.003a1 1 0 0 1 1.517-.859l4.997 2.997a1 1 0 0 1 0 1.718l-4.997 2.997A1 1 0 0 1 9 14.996z", key: "vp-play" }],
])

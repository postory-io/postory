/** An element's files from Media: a picked file as one, and the form's list with more added. */
import type { MediaAsset } from "@/services/mediaLibrary";
import { ELEMENT_FILES_MAX, type ElementFile } from "@/types/elements";

/** A Media file as an element's file. */
export function assetFile(asset: MediaAsset): ElementFile {
  return {
    assetId: asset.id,
    url: asset.url,
    width: asset.width ?? null,
    height: asset.height ?? null,
    altText: asset.alt_text ?? null,
    available: true,
    mediaType: asset.media_type === "video" ? "video" : asset.media_type === "audio" ? "audio" : "image",
    durationSeconds: asset.duration_seconds ?? null,
    fileName: asset.file_name ?? null,
  };
}

/** `images` with the Media files not in it yet, up to the most an item holds. */
export function withAssets(images: ElementFile[], assets: MediaAsset[]): ElementFile[] {
  const next = [...images];
  for (const asset of assets) {
    if (next.length >= ELEMENT_FILES_MAX || next.some((image) => image.assetId === asset.id)) continue;
    next.push(assetFile(asset));
  }
  return next;
}

export const sameFiles = (a: ElementFile[], b: ElementFile[]) =>
  a.length === b.length && a.every((image, i) => image.assetId === b[i].assetId);

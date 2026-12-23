import type { BackdropSettings } from "@/lib/backdropGeometry"
import { getApiBase } from "@/lib/apiBase"
import type { components } from "@/types/api.generated"

import { apiRequest } from "./api"
import type { MediaAsset } from "./mediaLibrary"

/**
 * A picture put on a background (`back/app/api/routes/media_backdrops.py`): a new file in Media made by code — no AI,
 * no credits — the original kept as it is. The result remembers its original, its background and its settings.
 */

export type BackdropRecipe = components["schemas"]["BackdropRecipe"]
/** What the window opens with: the picture that goes on a background (null: its original was deleted) and what it has now. */
export type BackdropState = components["schemas"]["BackdropState"]
export type BackdropPreset = NonNullable<BackdropRecipe["preset"]>
/** The new file (the original itself after "Remove background": `backdrop` null). */
export type BackdropResult = MediaAsset & { backdrop?: BackdropRecipe | null }

/** The ready-made backgrounds, the same for everyone, in the window's order. */
export const BACKDROP_PRESETS: readonly BackdropPreset[] = [
  "dusk", "ocean", "sunset", "mint", "lilac", "peach", "candy", "aurora", "forest", "midnight", "graphite", "paper",
]

export const backdropPresetUrl = (name: BackdropPreset) => `${getApiBase()}/api/media-library/backdrop-presets/${name}.jpg`

/** `imageId`: a Media file's, a post attachment's or a chat photo's id. */
export const readBackdrop = (imageId: string) =>
  apiRequest<BackdropState>(`/api/media-library/backdrop/${imageId}`)

/** `background`: a Media image's id, or `preset:<name>`. */
export const putOnBackground = (imageId: string, background: string, settings: BackdropSettings) =>
  apiRequest<BackdropResult>("/api/media-library/backdrop", {
    method: "POST", body: { image_id: imageId, background, ...settings },
  })

/** The original file back; the picture on its background stays in Media. */
export const removeBackground = (imageId: string) =>
  apiRequest<BackdropResult>("/api/media-library/backdrop", {
    method: "POST", body: { image_id: imageId, background: "none" },
  })

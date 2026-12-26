"use client"

import { X } from "lucide-react"
import { useIntl } from "react-intl"

import { heldImagePriceLine } from "@/components/chat/imageMode/imageAskPrice"
import { aiImageCheckingText } from "@/components/media/aiImageText"
import type { ImageTurnRequest } from "@/types/session"

import type { ComposerImageSettings } from "./useComposerImageSettings"

/**
 * The composer's line for a card's image turn it holds (Regenerate…, Try again…):
 * its words sent as they are redraw it, at the price shown; × drops it (the words then go as a
 * message). Edited, it says the agent reads them, with the model and price they are still drawn with.
 */
export function HeldImageChip({ turn, edited, elementPhotos, checking, refusal, imageSettings, onDrop }: {
  turn: ImageTurnRequest
  edited: boolean
  /** An element its words name has a picture: the price with photos. */
  elementPhotos: boolean
  /** Its elements is not read yet: no price is final (and, sent as it is, it waits). */
  checking: boolean
  /** Why it cannot be sent as it is (too many photos): said instead of the price. */
  refusal: string | null
  imageSettings: ComposerImageSettings | null | undefined
  onDrop: () => void
}) {
  const intl = useIntl()
  const model = imageSettings?.models?.models.find((m) => m.id === turn.model) ?? null
  const withPhotos = turn.references.length > 0 || elementPhotos
  // Edited, the words go as a message: the chip stays, naming them.
  const line = heldImagePriceLine({ edited, model, withPhotos, checking, resolution: turn.resolution }, intl)
    ?? (edited
      ? intl.formatMessage({ id: "chat.image.held_edited", defaultMessage: "Edited — the agent will read this as a message" })
      : intl.formatMessage({ id: "chat.image.held", defaultMessage: "Image · send as is to redraw" }))
  return (
    <div data-testid="held-image-chip" data-state={edited ? "edited" : "held"} className="flex items-center gap-1.5 px-3 pt-2 text-xs text-dim">
      {refusal
        ? <span role="alert" className="text-block-text">{refusal}</span>
        : <span role={checking && !edited ? "status" : undefined}>{checking && !edited ? aiImageCheckingText(intl) : line}</span>}
      <button
        type="button"
        data-testid="held-image-chip-drop"
        aria-label={intl.formatMessage({ id: "chat.image.held_drop", defaultMessage: "Send as a message instead" })}
        onClick={onDrop}
        className="tap-target rounded p-0.5 hover:bg-panel hover:text-ink"
      >
        <X className="size-3" aria-hidden />
      </button>
    </div>
  )
}

/**
 * The held turn as it is sent: a model, shape or tier the user changed in the composer after
 * the card filled it wins over the card's own (`at`: the settings when it was filled).
 */
export function withChangedSettings(
  turn: ImageTurnRequest,
  at: { model: string | null; aspect: string; resolution: string | null } | null,
  imageSettings: ComposerImageSettings | null | undefined,
): ImageTurnRequest {
  if (!at || !imageSettings) return turn
  const now = { model: imageSettings.modelId, aspect: imageSettings.shapeFor(turn.references.length > 0), resolution: imageSettings.resolution }
  const modelChanged = !!now.model && now.model !== at.model
  return {
    ...turn,
    ...(modelChanged ? { model: now.model as string } : {}),
    ...(now.aspect !== at.aspect ? { aspect: now.aspect } : {}),
    ...(modelChanged || now.resolution !== at.resolution ? { resolution: now.resolution } : {}),
  }
}

/** The settings in force when a card's turn is put in the composer (for {@link withChangedSettings}). */
export function settingsAt(turn: ImageTurnRequest | undefined, imageSettings: ComposerImageSettings | null | undefined) {
  if (!turn || !imageSettings) return null
  return { model: imageSettings.modelId, aspect: imageSettings.shapeFor(turn.references.length > 0), resolution: imageSettings.resolution }
}

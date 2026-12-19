"use client"

import * as React from "react"
import { useIntl } from "react-intl"

import type { ImageCardDetails } from "@/components/chat/cards/imageCardDetails"
import { imageReferenceNames } from "@/components/chat/cards/imageCardDetails"
import { aiImageAspectLabel } from "@/components/media/aiImageText"
import { ViewerFacts, ViewerPrompt, ViewerRow } from "@/components/media/viewerParts"

/**
 * A generated image's details beside it in the viewer: the exact prompt sent to the
 * image model (never Postory's own template), with Copy, then the model, shape, resolution and the
 * photos it started from — the media library's details column, for a chat image.
 */
export function GeneratedImageInfo({ details }: { details: ImageCardDetails }) {
  const intl = useIntl()
  const promptLabel = intl.formatMessage({ id: "chat.image.prompt_sent", defaultMessage: "Prompt sent" })
  // A base is changed into the image; an example is only followed (its look, not its subject).
  const photos = imageReferenceNames(details.references.filter((ref) => ref.role !== "example"), intl, "conjunction")
  const examples = imageReferenceNames(details.references.filter((ref) => ref.role === "example"), intl, "conjunction")
  return (
    <section className="flex min-w-0 flex-col gap-4" data-testid="generated-image-info"
      aria-label={intl.formatMessage({ id: "chat.image.details", defaultMessage: "Image details" })}>
      {details.prompt && (
        <ViewerPrompt text={details.prompt} label={promptLabel} testId="generated-image-prompt"
          note={details.verbatim && (
            <p className="text-xs text-dim" data-testid="generated-image-verbatim">
              {intl.formatMessage({ id: "chat.image.prompt_verbatim", defaultMessage: "Your own prompt, sent as written" })}
            </p>
          )} />
      )}
      <ViewerFacts>
        {details.modelLabel && (
          <ViewerRow label={intl.formatMessage({ id: "media_library.info_model", defaultMessage: "Model" })} testId="generated-image-model">{details.modelLabel}</ViewerRow>
        )}
        {details.aspect && (
          <ViewerRow label={intl.formatMessage({ id: "ai_image.aspect_label", defaultMessage: "Shape" })} testId="generated-image-aspect">
            {aiImageAspectLabel(details.aspect, intl)}
          </ViewerRow>
        )}
        {details.resolution && (
          <ViewerRow label={intl.formatMessage({ id: "ai_image.resolution_label", defaultMessage: "Resolution" })} testId="generated-image-resolution">{details.resolution}</ViewerRow>
        )}
        {photos && (
          <ViewerRow label={intl.formatMessage({ id: "chat.image.base_photos", defaultMessage: "Started from" })} testId="generated-image-photos">
            <span className="inline-block first-letter:uppercase">{photos}</span>
          </ViewerRow>
        )}
        {details.charged && (
          <ViewerRow label={intl.formatMessage({ id: "ai_video.chat.credits_label", defaultMessage: "Cost" })} testId="generated-image-charged">{details.charged}</ViewerRow>
        )}
        {examples && (
          <ViewerRow label={intl.formatMessage({ id: "chat.image.style_examples", defaultMessage: "Style example" })} testId="generated-image-examples">
            <span className="inline-block first-letter:uppercase">{examples}</span>
          </ViewerRow>
        )}
      </ViewerFacts>
    </section>
  )
}

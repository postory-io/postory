"use client"

import { Film, ImageOff } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { Hint } from "@/components/ui/tooltip"

import type { MediaAiInput } from "./mediaAiEdit"

/** "Start photo", "End photo", "Reference video · 6 s", "Reference photo", "Photo", "Style example". */
export function aiInputName(input: Pick<MediaAiInput, "role" | "seconds">, intl: IntlShape): string {
  switch (input.role) {
    case "start": return intl.formatMessage({ id: "media_edit.input_start", defaultMessage: "Start photo" })
    case "end": return intl.formatMessage({ id: "media_edit.input_end", defaultMessage: "End photo" })
    case "reference_photo": return intl.formatMessage({ id: "media_edit.input_reference_photo", defaultMessage: "Reference photo" })
    case "example": return intl.formatMessage({ id: "media_edit.input_example", defaultMessage: "Style example" })
    case "reference": return input.seconds != null
      ? intl.formatMessage({ id: "media_edit.input_reference_s", defaultMessage: "Reference video · {seconds} s" }, { seconds: Math.round(input.seconds) })
      : intl.formatMessage({ id: "media_edit.input_reference", defaultMessage: "Reference video" })
    default: return intl.formatMessage({ id: "media_edit.input_photo", defaultMessage: "Photo" })
  }
}

/**
 * What an AI file was made from, small ("the assets attached to it
 * shown too"): each start / end photo, input photo and reference clip as a thumb named on hover;
 * one deleted or expired since as a dashed "Gone" tile, never a broken image.
 */
export function MediaAiInputs({ inputs, testId }: { inputs: MediaAiInput[]; testId: string }) {
  const intl = useIntl()
  if (inputs.length === 0) return null
  const gone = intl.formatMessage({ id: "media_edit.input_gone", defaultMessage: "Gone" })
  return (
    <ul className="flex flex-wrap gap-1.5" data-testid={testId}>
      {inputs.map((input, index) => {
        const name = aiInputName(input, intl)
        return (
          <li key={`${input.role}-${input.id}-${index}`} data-available={input.available} data-role={input.role}>
            <Hint content={input.available ? name : `${name} · ${intl.formatMessage({ id: "media_edit.input_gone_hint", defaultMessage: "deleted since" })}`}>
              {input.available && input.url ? (
                <span className="relative block size-12 overflow-hidden rounded-lg border border-line2 bg-panel" tabIndex={0} aria-label={name}>
                  {input.media_type === "video" ? (
                    <>
                      <video src={`${input.url}#t=0.1`} muted playsInline preload="metadata" className="size-full object-cover" aria-hidden />
                      <Film className="absolute bottom-0.5 left-0.5 size-3 text-white drop-shadow" aria-hidden />
                    </>
                  ) : (
                    // eslint-disable-next-line @next/next/no-img-element -- a stored photo, shown as it is
                    <img src={input.url} alt="" className="size-full object-cover" />
                  )}
                </span>
              ) : (
                <span tabIndex={0} aria-label={`${name}: ${gone}`}
                  className="flex size-12 flex-col items-center justify-center gap-0.5 rounded-lg border border-dashed border-line2 text-[10px] leading-none text-faint">
                  <ImageOff className="size-3.5" aria-hidden />
                  {gone}
                </span>
              )}
            </Hint>
          </li>
        )
      })}
    </ul>
  )
}

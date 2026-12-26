"use client"

import { useEffect, useRef, useState, type RefObject } from "react"
import { ImagePlus, Loader2 } from "lucide-react"
import { useIntl } from "react-intl"

import { aiImageFailureText, aiImagePriceText } from "@/components/media/aiImageText"
import { readLastPick } from "@/components/media/aiImageMemory"
import { namesCredits } from "@/components/media/aiPriceText"
import type { useAiImageGeneration } from "@/components/media/useAiImageGeneration"
import { aiImagePrice } from "@/components/media/useAiImageForm"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

export interface MadeBackground {
  id: string
  url: string
  /** What the user asked for: the background's name. */
  words: string
}

/** What the image model is told round the user's words: something to lay a picture on, not a picture of its own. */
const asBackground = (words: string) =>
  `A clean abstract background to place a screenshot on: ${words}. Soft and uncluttered, edge to edge. No text, no letters, no logos, no devices, no frames, no people.`

/**
 * One line of words and Generate, over the Brand backgrounds: the image made is the chosen background. `askedRef` (the
 * words sent) and `handedRef` (the image already chosen) are kept beside `ai`, which outlives this line: closed while an
 * image is drawn or shown again after it, each image is handed over once, under its own words.
 */
export function BackdropGenerate({ ai, askedRef, handedRef, onMade }: {
  ai: ReturnType<typeof useAiImageGeneration>
  askedRef: RefObject<string>
  handedRef: RefObject<string | null>
  onMade: (made: MadeBackground) => void
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  const field = useRef<HTMLInputElement>(null)
  const [words, setWords] = useState("")
  const { models, phase, start, recheck } = ai
  const last = readLastPick().model
  const model = models?.models.find((item) => item.id === last) ?? models?.models.find((item) => item.id === models.default_model) ?? models?.models[0] ?? null
  const price = model ? aiImagePrice(model, false) : null
  const working = phase.kind === "working"
  const label = formatMessage({ id: "backdrop.generate_words", defaultMessage: "Describe the background" })

  useEffect(() => { field.current?.focus() }, [])

  useEffect(() => {
    if (phase.kind !== "done" || handedRef.current === phase.generation.id) return
    const { id, asset_id: assetId, asset_url: url } = phase.generation
    if (!assetId || !url) return
    handedRef.current = id
    onMade({ id: assetId, url, words: askedRef.current })
  }, [phase, onMade, askedRef, handedRef])

  const submit = () => {
    const text = words.trim()
    if (!text || !model || !models || working) return
    askedRef.current = text
    // Its failure is in `phase`; the plan's own dialog says a limit.
    void start({
      prompt: asBackground(text), model: model.id, source: "backdrop",
      aspect: models.aspects.includes("16:9") ? "16:9" : models.aspects[0],
    }).catch(() => undefined)
  }

  return (
    <form className="flex flex-col gap-1.5" data-testid="backdrop-generate"
      onSubmit={(event) => { event.preventDefault(); submit() }}>
      <div className="flex gap-2">
        <Input ref={field} value={words} onChange={(event) => setWords(event.target.value)} aria-label={label} maxLength={300}
          placeholder={formatMessage({ id: "backdrop.generate_example", defaultMessage: "Soft purple waves with light grain" })}
          className="h-9 flex-1 px-3 max-md:h-11" />
        <Button type="submit" size="sm" className="h-9 max-md:h-11" disabled={!model || !words.trim()} aria-disabled={working} data-testid="backdrop-generate-start">
          {working ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ImagePlus className="size-4" aria-hidden />}
          {formatMessage({ id: "backdrop.generate", defaultMessage: "Generate" })}
        </Button>
      </div>
      {phase.kind === "failed" ? (
        <p role="alert" className="text-[13px] text-pretty text-danger">{aiImageFailureText(phase.code, intl, phase.retryAt, model?.id)}</p>
      ) : phase.kind === "unknown" ? (
        <Button type="button" variant="outline" size="sm" className="self-start" onClick={() => recheck(phase.id)}>
          {formatMessage({ id: "backdrop.retry", defaultMessage: "Try again" })}
        </Button>
      ) : (
        <p role="status" className="text-[13px] text-faint">
          {working
            ? formatMessage({ id: "backdrop.generating", defaultMessage: "Drawing your background…" })
            : price !== null && namesCredits(price) ? aiImagePriceText(price, intl) : null}
        </p>
      )}
    </form>
  )
}

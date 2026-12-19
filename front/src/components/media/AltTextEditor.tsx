"use client"

import { useId, useState } from "react"
import { Check, Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { useNetworks } from "@/contexts/NetworksContext"
import { apiErrorText } from "@/lib/apiErrorText"
import type { NetworksCatalog } from "@/lib/networkLimits"
import { cn } from "@/lib/utils"
import { ALT_TEXT_MAX, updateMediaAlt, type AttachedMedia } from "@/services/mediaLibrary"

export interface AltLimit {
  platform: string
  label: string
  limit: number
}

/**
 * Each selected network's alt limit from the registry (`media.alt_text_max`),
 * never above what Postory stores. A network that sends no alt is left out.
 */
export function altLimits(catalog: NetworksCatalog | null, platforms: string[]): AltLimit[] {
  const out: AltLimit[] = []
  for (const platform of platforms) {
    const network = catalog?.networks.find((n) => n.platform === platform)
    const max = network?.media?.alt_text_max
    if (!network || max == null) continue
    out.push({ platform, label: network.label, limit: Math.min(max, ALT_TEXT_MAX) })
  }
  return out
}

/** Characters as the server counts them (code points of the trimmed text). */
export function altLength(value: string): number {
  return Array.from(value.trim()).length
}

/** What holds the alt: one post attachment, or any other owner through its own `save` (a library file). */
type Target =
  | { postId: string; mediaId: string; sessionId?: string; save?: never }
  | { save: (altText: string | null) => Promise<{ alt_text?: string | null }>; postId?: never; mediaId?: never; sessionId?: never }

type Props = Target & {
  initialAlt?: string | null
  /** The networks the post goes to: each one's limit is shown. */
  platforms: string[]
  /** The image, shown beside the field when given. */
  imageUrl?: string
  onSaved?: (media: AttachedMedia) => void
}

/**
 * Alt text for one attachment: a description for
 * screen readers, sent with the image to X, Threads and Bluesky. The counter
 * is the tightest limit of the post's networks; each network's own is listed.
 */
export function AltTextEditor({ postId, mediaId, initialAlt, platforms, imageUrl, sessionId, save: saveAlt, onSaved }: Props) {
  const intl = useIntl()
  const catalog = useNetworks()
  const fieldId = useId()
  const [saved, setSaved] = useState(initialAlt ?? "")
  const [value, setValue] = useState(initialAlt ?? "")
  const [saving, setSaving] = useState(false)
  const [justSaved, setJustSaved] = useState(false)

  const limits = altLimits(catalog, platforms)
  const limit = limits.length ? Math.min(...limits.map((l) => l.limit)) : ALT_TEXT_MAX
  const length = altLength(value)
  const over = length > limit
  const dirty = value.trim() !== saved.trim()

  const save = async () => {
    setSaving(true)
    try {
      const altText = value.trim() || null
      if (saveAlt) {
        const owner = await saveAlt(altText)
        setSaved(owner.alt_text ?? "")
        setValue(owner.alt_text ?? "")
      } else if (postId && mediaId) {
        const media = await updateMediaAlt(postId, mediaId, altText, sessionId)
        setSaved(media.alt_text ?? "")
        setValue(media.alt_text ?? "")
        onSaved?.(media)
      }
      setJustSaved(true)
    } catch (err) {
      toast.error(intl.formatMessage({ id: "alt_text.save_failed", defaultMessage: "Couldn't save the alt text" }), {
        description: apiErrorText(err, intl),
      })
      throw err
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="flex flex-col gap-2" data-testid="alt-text-editor">
      <div className="flex gap-3">
        {imageUrl && (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={imageUrl} alt="" className="size-16 shrink-0 rounded-lg border border-line2 object-cover" />
        )}
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          <label htmlFor={fieldId} className="text-sm font-medium">
            {intl.formatMessage({ id: "alt_text.label", defaultMessage: "Alt text" })}
          </label>
          <Textarea
            id={fieldId}
            value={value}
            onChange={(e) => {
              setValue(e.target.value)
              setJustSaved(false)
            }}
            rows={3}
            placeholder={intl.formatMessage({
              id: "alt_text.placeholder",
              defaultMessage: "Describe the image for people who can't see it",
            })}
            aria-invalid={over || undefined}
            aria-describedby={`${fieldId}-count`}
          />
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div id={`${fieldId}-count`} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-dim">
          <span className={cn("tabular-nums", over && "font-medium text-danger")} data-testid="alt-text-count">
            {intl.formatMessage(
              { id: "alt_text.count", defaultMessage: "{length} / {limit}" },
              { length, limit },
            )}
          </span>
          {limits.map((l) => (
            <span key={l.platform} className={cn("tabular-nums", length > l.limit && "text-danger")}>
              {intl.formatMessage(
                { id: "alt_text.network_limit", defaultMessage: "{network} {limit}" },
                { network: l.label, limit: l.limit },
              )}
            </span>
          ))}
        </div>
        <Button size="sm" onClick={() => void save().catch(() => undefined)} disabled={!dirty || over || saving}>
          {saving ? <Loader2 className="size-4 animate-spin" aria-hidden /> : justSaved && !dirty ? <Check className="size-4" aria-hidden /> : null}
          {justSaved && !dirty
            ? intl.formatMessage({ id: "alt_text.saved", defaultMessage: "Saved" })
            : intl.formatMessage({ id: "alt_text.save", defaultMessage: "Save alt text" })}
        </Button>
      </div>
    </div>
  )
}

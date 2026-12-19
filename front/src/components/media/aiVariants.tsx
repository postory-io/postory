"use client"

import { useIntl } from "react-intl"

import { SegmentGroup, SettingsSection } from "@/components/chat/composer/settings"

/**
 * Variants: how many takes of one prompt a Generate makes,
 * to compare and keep the best — each its own generation at the same price. The server's `MAX_VARIANTS`.
 */
export const MAX_VARIANTS = 4

/**
 * The most takes a Generate may make here: the post's free places (one more when the first takes an old
 * file's place: only it replaces, the others are added), 1 to 4; none known (the library): 4.
 */
export function variantsCap(freePlaces: number | null | undefined, replacing: boolean): number {
  if (freePlaces == null) return MAX_VARIANTS
  return Math.max(1, Math.min(MAX_VARIANTS, freePlaces + (replacing ? 1 : 0)))
}

/**
 * A set of takes as one state: working while any is, then a take whose outcome is unknown, then done
 * when any was made (the first made), else the first failure. One take is itself.
 */
export function summarizeTakes<P extends { kind: string }>(takes: P[]): P {
  return takes.find((t) => t.kind === "working")
    ?? takes.find((t) => t.kind === "unknown")
    ?? takes.find((t) => t.kind === "done")
    ?? takes[0]
}

/** A start's generations in order: the server's `variant_ids` (the first included), or the one it answered. */
export function takeIds(generation: { id: string; variant_ids?: string[] | null }): string[] {
  const ids = generation.variant_ids?.length ? generation.variant_ids : [generation.id]
  return ids.includes(generation.id) ? ids : [generation.id, ...ids]
}

/**
 * The Variants setting (1–4), the neighbouring settings' look. Counts past `cap` (the post's free places)
 * are off, said under the choices.
 */
export function VariantsSection({ value, onChange, cap, onPost }: {
  value: number
  onChange: (n: number) => void
  /** The most this Generate may make (`variantsCap`). */
  cap: number
  /** The cap is a post's room (said so when it holds the choices back). */
  onPost: boolean
}) {
  const { formatMessage } = useIntl()
  return (
    <SettingsSection
      label={formatMessage({ id: "ai_variants.label", defaultMessage: "Variants" })}
      aside={formatMessage({ id: "ai_variants.hint", defaultMessage: "Takes of this prompt to compare" })}
      data-testid="ai-variants"
    >
      <SegmentGroup
        value={String(Math.min(value, cap))}
        onChange={(v) => onChange(Number(v))}
        data-testid="ai-variants-choice"
        options={Array.from({ length: MAX_VARIANTS }, (_, i) => i + 1).map((n) => ({
          value: String(n),
          label: String(n),
          ...(n > cap ? { disabled: true } : {}),
        }))}
      />
      {onPost && cap < MAX_VARIANTS && (
        <p className="text-xs text-faint" data-testid="ai-variants-cap">
          {formatMessage(
            { id: "ai_variants.post_cap", defaultMessage: "{count, plural, one {Only # fits this post} other {Up to # fit this post}}" },
            { count: cap },
          )}
        </p>
      )}
    </SettingsSection>
  )
}

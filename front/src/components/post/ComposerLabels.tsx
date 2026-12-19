"use client"

import { useRef, useState } from "react"
import { Tag } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { LabelPicker } from "@/components/labels/LabelPicker"
import { LabelChip } from "@/components/labels/LabelChip"
import { attachPostLabel, detachPostLabel } from "@/services/postLabels"
import { useLiveLabels } from "@/components/labels/usePostLabels"
import type { PostLabel } from "@/types/postLabel"

/**
 * The composer's tags: a tag button in the account row that
 * opens the shared picker, and the post's tags as chips. A tick applies at
 * once; an unsaved composer makes its draft first, the way an upload does.
 * `openKey` names one opening of the composer: a new one starts from `initial`.
 * A tag renamed, recoloured or deleted meanwhile shows as it is now (a deleted one drops).
 */
export function useComposerLabels(openKey: string, initial: PostLabel[] | undefined, ensurePostId: () => Promise<string>) {
  const [state, setState] = useState({ key: openKey, labels: initial ?? [] })
  if (state.key !== openKey) setState({ key: openKey, labels: initial ?? [] })
  // The writes still under way: what reads the post's saved tags (Save as set) waits for them.
  const writes = useRef(new Set<Promise<void>>())
  const toggle = (label: PostLabel, on: boolean) => {
    const write = (async () => {
      const postId = await ensurePostId()
      const labels = on ? await attachPostLabel(postId, label.id) : await detachPostLabel(postId, label.id)
      setState((prev) => ({ ...prev, labels }))
    })()
    writes.current.add(write)
    const done = () => { writes.current.delete(write) }
    write.then(done, done)
    return write
  }
  /** Every tag write under way has landed; throws the failure of one that did not. */
  const settled = async () => { await Promise.all([...writes.current]) }
  const labels = useLiveLabels(state.key === openKey ? state.labels : initial ?? [])
  return { labels, toggle, settled }
}

export function ComposerLabelsButton({
  labels,
  onToggle,
  disabled = false,
  labeled = false,
}: {
  labels: PostLabel[]
  onToggle: (label: PostLabel, on: boolean) => Promise<void>
  disabled?: boolean
  /** "Tags" spelled out beside the icon (the composer's footer). */
  labeled?: boolean
}) {
  const intl = useIntl()
  const title = intl.formatMessage({ id: "composer.labels.button", defaultMessage: "Tags" })
  // Disabled (a save or a delivery under way) closes an open picker too: a tick
  // then would tag a draft other than the one being saved.
  const [opened, setOpened] = useState(false)
  return (
    <Popover open={opened && !disabled} onOpenChange={setOpened}>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size={labeled ? "sm" : "icon-sm"}
          disabled={disabled}
          data-testid="composer-labels"
          aria-label={labeled ? undefined : title}
          className={labeled ? "h-9 gap-1.5 px-2.5 text-foreground" : "relative text-foreground"}
        >
          <Tag className="size-4" />
          {labeled && title}
          {labeled && labels.length > 0 && <span className="tabular-nums text-muted-foreground">{labels.length}</span>}
          {!labeled && labels.length > 0 && (
            <span className="absolute -top-1 -right-1 flex size-3.5 items-center justify-center rounded-full bg-accent font-mono text-[8px] text-accent-foreground">
              {labels.length}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-64 p-2">
        <p className="mb-1.5 text-sm font-semibold text-foreground">{title}</p>
        <LabelPicker
          selectedIds={labels.map((label) => label.id)}
          onToggle={(label, on) => (disabled ? Promise.resolve() : onToggle(label, on))}
        />
      </PopoverContent>
    </Popover>
  )
}

/** The post's tags under the account row; nothing when it has none. */
export function ComposerLabelChips({ labels }: { labels: PostLabel[] }) {
  if (labels.length === 0) return null
  return (
    <div className="flex flex-wrap items-center gap-1" data-testid="composer-label-chips">
      {labels.map((label) => <LabelChip key={label.id} label={label} />)}
    </div>
  )
}

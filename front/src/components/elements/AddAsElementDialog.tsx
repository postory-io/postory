"use client"

import { useMemo, useState, type RefObject } from "react"
import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { SegmentGroup } from "@/components/chat/composer/settings"
import { SearchField } from "@/components/chat/composer/settings/SearchField"
import { Button } from "@/components/ui/button"
import { useDiscardGuard } from "@/components/ui/discard-guard"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useElements } from "@/hooks/useElements"
import { useSkills } from "@/hooks/useSkills"
import { ApiError } from "@/services/api"
import type { MediaAsset } from "@/services/mediaLibrary"
import {
  ELEMENT_FILES_MAX, PHOTO_ONLY_CATEGORIES, VOICE_SAMPLE_MAX_SECONDS, VOICE_SAMPLE_MIN_SECONDS, type Element, type ElementCategory,
  type ElementDraft,
} from "@/types/elements"

import { assetFile } from "./elementFiles"
import { ElementFields } from "./ElementForm"
import { trackElementCreated, type ElementSource } from "./elementSaved"
import { searchElements } from "./elementText"
import { ElementThumb } from "./ElementThumb"
import { voiceSampleRefusal } from "./VoiceSampleField"
import { voiceStart, type ConnectorVoice } from "./voiceStart"

type Mode = "new" | "existing"

/**
 * "Add as element" on a photo or video: the element form with this file already in it
 * — name, category with its line, text — or "Add to existing", one of the user's characters, props,
 * locations or brands with room for one more file (4 at most); a text takes none. An audio file is a voice's
 * sample: the form starts on Voice, and "Add to existing" offers the voices with no sample yet.
 * A file added to an existing element sits beside its files, never in place of one ("…"):
 * the list says so, and once added the dialog becomes that element's form with every file in it,
 * the old one there to remove; a new element closes at once.
 */
export function AddAsElementDialog({ asset, voice, category, onSaved, onOpenChange, source }: {
  /** The file, in Media; null: closed. */
  asset: MediaAsset | null
  /** The connector voice an audio was spoken in: the new voice starts named after it, its text saying which. */
  voice?: ConnectorVoice | null
  /** A new element starts on this category (a character or location sheet's Save as …). */
  category?: ElementCategory | null
  /** The element the file went into (made, or added to): its host may offer Edit element from then on. */
  onSaved?: (item: Element) => void
  onOpenChange: (open: boolean) => void
  source: ElementSource
}) {
  const open = asset !== null
  const guard = useDiscardGuard(onOpenChange)
  return (
    <>
    <ResponsiveModal open={open} onOpenChange={guard.onOpenChange} variant="dialog">
      <ResponsiveModalContent className="md:max-w-xl" data-testid="add-as-element">
        {asset && <AddAsElementBody key={asset.id} asset={asset} voice={voice} category={category} onSaved={onSaved} source={source} dirtyRef={guard.dirty} onDone={() => onOpenChange(false)} />}
      </ResponsiveModalContent>
    </ResponsiveModal>
    {guard.confirm}
    </>
  )
}

function AddAsElementBody({ asset, voice, category, onSaved, source, dirtyRef, onDone }: {
  asset: MediaAsset
  voice?: ConnectorVoice | null
  category?: ElementCategory | null
  onSaved?: (item: Element) => void
  source: ElementSource
  dirtyRef: RefObject<boolean>
  onDone: () => void
}) {
  const intl = useIntl()
  const { items, isLoading, create, update } = useElements()
  const { skills } = useSkills()
  const onSkills = useMemo(() => skills.filter((skill) => skill.enabled), [skills])
  const takenSlugs = useMemo(() => new Set(items.map((item) => item.slug)), [items])
  // A video goes only to a brand or other element: a character, prop or location keeps photos; audio only to a
  // voice that has no sample yet, and a voice takes no picture.
  const audio = asset.media_type === "audio"
  const visual = useMemo(
    () => (audio
      ? items.filter((item) => item.category === "voice" && !item.images.some((file) => file.available && file.mediaType === "audio"))
      : items.filter((item) => item.category !== "voice" && (asset.media_type !== "video" || !PHOTO_ONLY_CATEGORIES.includes(item.category)))),
    [items, asset.media_type, audio],
  )
  const [mode, setMode] = useState<Mode>("new")
  // The element this file was just added to: its form, every file in it (the old one there to remove).
  const [added, setAdded] = useState<Element | null>(null)
  const start = useMemo(
    () => ({
      files: [assetFile(asset)],
      ...(audio ? { category: "voice" as const, ...voiceStart(voice) } : category ? { category } : {}),
    }),
    [asset, audio, voice, category],
  )

  const createOne = async (draft: ElementDraft) => {
    const item = await create(draft)
    trackElementCreated(item, source)
    onSaved?.(item)
    toast.success(intl.formatMessage({ id: "elements.add_as.created", defaultMessage: "Saved as @{slug}" }, { slug: item.slug }))
    onDone()
  }

  const header = (
    <ResponsiveModalHeader className="px-0 text-left md:px-6 md:pt-6">
      <ResponsiveModalTitle className="text-lg">
        {added
          ? intl.formatMessage({ id: "elements.add_as.edit_title", defaultMessage: "Edit @{slug}" }, { slug: added.slug })
          : intl.formatMessage({ id: "elements.add_as.title", defaultMessage: "Add as element" })}
      </ResponsiveModalTitle>
      <ResponsiveModalDescription>
        {intl.formatMessage({ id: "elements.add_as.description", defaultMessage: "Use this file again in any chat or prompt by its @ name." })}
      </ResponsiveModalDescription>
    </ResponsiveModalHeader>
  )

  if (added) {
    return (
      <>
        {header}
        <div className="flex min-h-0 flex-1 flex-col">
          <p role="status" className="mt-3 rounded-md bg-seg-track px-3 py-2.5 text-xs text-dim md:mx-6" data-testid="add-as-element-added">
            {intl.formatMessage(
              { id: "elements.add_as.added_note", defaultMessage: "Added to @{slug} — it now has {count} files. Nothing was replaced: remove the old one here if this file replaces it." },
              { slug: added.slug, count: added.images.length },
            )}
          </p>
          <ElementFields item={added} skills={onSkills} takenSlugs={takenSlugs} elements={items} dirtyRef={dirtyRef} onCancel={onDone} onSubmit={async (draft) => {
            const saved = await update(added.id, draft)
            toast.success(intl.formatMessage({ id: "elements.add_as.saved", defaultMessage: "Saved @{slug}" }, { slug: saved.slug }))
            onDone()
          }} />
        </div>
      </>
    )
  }

  return (
    <>
    {header}
    <div className="flex min-h-0 flex-1 flex-col">
      {visual.length > 0 && (
        <div className="pt-3 md:px-6">
          <Tabs value={mode} onValueChange={(next) => setMode(next as Mode)}>
            <TabsList variant="line" className="w-full justify-start gap-5" data-testid="add-as-element-mode">
              <TabsTrigger value="new" className="flex-none rounded-none px-0.5 pb-2.5 pt-0.5 text-[13px] text-dim hover:text-ink data-[state=active]:text-ink">
                {intl.formatMessage({ id: "elements.new", defaultMessage: "New element" })}
              </TabsTrigger>
              <TabsTrigger value="existing" className="flex-none rounded-none px-0.5 pb-2.5 pt-0.5 text-[13px] text-dim hover:text-ink data-[state=active]:text-ink" data-testid="add-as-element-existing-tab">
                {intl.formatMessage({ id: "elements.add_as.existing", defaultMessage: "Add to existing" })}
              </TabsTrigger>
            </TabsList>
          </Tabs>
        </div>
      )}
      {mode === "new" || visual.length === 0 ? (
        isLoading ? (
          <div className="flex justify-center py-10"><Loader2 className="size-5 animate-spin text-faint" aria-hidden /></div>
        ) : (
          <ElementFields item={null} start={start} skills={onSkills} takenSlugs={takenSlugs} elements={items} dirtyRef={dirtyRef} onCancel={onDone} onSubmit={createOne} />
        )
      ) : (
        <AddToExisting asset={asset} items={visual} onCancel={onDone} onAdd={async (item) => {
          // A voice's one sample takes the place of a deleted one.
          const updated = await update(item.id, { assetIds: audio ? [asset.id] : [...item.images.map((image) => image.assetId), asset.id] })
          onSaved?.(updated)
          if (!audio) {
            setAdded({ ...updated })
            return
          }
          toast.success(intl.formatMessage({ id: "elements.add_as.added", defaultMessage: "Added to @{slug}" }, { slug: item.slug }))
          onDone()
        }} />
      )}
    </div>
    </>
  )
}

/** The user's elements with files, searched; one already holding 4 files, or this one, cannot take it and says so. */
function AddToExisting({ asset, items, onCancel, onAdd }: {
  asset: MediaAsset
  items: Element[]
  onCancel: () => void
  onAdd: (item: Element) => Promise<void>
}) {
  const intl = useIntl()
  const audio = asset.media_type === "audio"
  const [query, setQuery] = useState("")
  const [picked, setPicked] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const found = searchElements(items, query)
  const target = items.find((item) => item.id === picked) ?? null

  const add = async () => {
    if (!target) return
    // A voice takes one MP3/WAV of 2–15 s (a retry of a sample out of range could never work).
    const refused = target.category === "voice" ? voiceSampleRefusal(asset, intl) : null
    if (refused) {
      setError(refused)
      return
    }
    setSaving(true)
    setError(null)
    try {
      await onAdd(target)
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null
      setError(code === "element_not_found"
        ? intl.formatMessage({ id: "elements.form.gone", defaultMessage: "This element was deleted. Close the form to see your elements." })
        : code === "element_voice_sample"
          ? intl.formatMessage(
            { id: "elements.form.voice_sample", defaultMessage: "A voice keeps one audio sample: an MP3 or WAV of {least}–{most} seconds." },
            { least: VOICE_SAMPLE_MIN_SECONDS, most: VOICE_SAMPLE_MAX_SECONDS },
          )
          : intl.formatMessage({ id: "elements.add_as.add_failed", defaultMessage: "Couldn’t add the file. Try again." }))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pt-4 md:px-6">
        {!audio && (
          <p className="text-xs text-dim" data-testid="add-as-element-adds">
            {intl.formatMessage({ id: "elements.add_as.adds_note", defaultMessage: "Adds this file next to the element’s files — nothing is replaced." })}
          </p>
        )}
        <SearchField value={query} onChange={setQuery} label={intl.formatMessage({ id: "elements.search", defaultMessage: "Search elements" })} data-testid="add-as-element-search" />
        {found.length === 0 ? (
          <p role="status" className="rounded-md bg-seg-track px-3 py-3 text-center text-xs text-dim">
            {intl.formatMessage({ id: "elements.no_match", defaultMessage: "Nothing matches “{query}”" }, { query: query.trim() })}
          </p>
        ) : (
          <SegmentGroup
            aria-label={intl.formatMessage({ id: "elements.menu.label", defaultMessage: "Your elements" })}
            columns={1}
            variant="list"
            value={picked}
            onChange={setPicked}
            options={found.map((item) => {
              const has = item.images.some((image) => image.assetId === asset.id)
              const voice = item.category === "voice"
              const full = !voice && item.images.length >= ELEMENT_FILES_MAX
              return {
                value: item.id,
                label: item.name,
                icon: <ElementThumb item={item} />,
                disabled: has || full,
                hint: has
                  ? intl.formatMessage({ id: "elements.add_as.has_it", defaultMessage: "@{slug} · already has this file" }, { slug: item.slug })
                  : voice
                    ? intl.formatMessage({ id: "elements.add_as.voice_room", defaultMessage: "@{slug} · no voice sample yet" }, { slug: item.slug })
                  : full
                    ? intl.formatMessage({ id: "elements.add_as.full", defaultMessage: "@{slug} · full: {max} of {max} files" }, { slug: item.slug, max: ELEMENT_FILES_MAX })
                    : intl.formatMessage(
                      { id: "elements.add_as.room", defaultMessage: "@{slug} · {count} of {max} files · this becomes file {next}" },
                      { slug: item.slug, count: item.images.length, max: ELEMENT_FILES_MAX, next: item.images.length + 1 },
                    ),
              }
            })}
            data-testid="add-as-element-options"
          />
        )}
        {error && <p className="text-sm text-block-text" role="alert">{error}</p>}
      </div>
      <div className="flex flex-col-reverse gap-2 pt-5 sm:flex-row sm:items-center sm:justify-end md:px-6 md:pb-6">
        {!target && (
          <p className="text-center text-xs text-muted-foreground sm:text-right" data-testid="add-as-element-reason">
            {intl.formatMessage({ id: "elements.add_as.pick", defaultMessage: "Pick an element" })}
          </p>
        )}
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>
          {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
        </Button>
        <Button type="button" variant="accent" disabled={!target || saving} onClick={() => void add()} data-testid="add-as-element-add">
          {saving && <Loader2 className="size-4 animate-spin" aria-hidden />}
          {target && target.category !== "voice"
            ? intl.formatMessage({ id: "elements.add_as.add_as_file", defaultMessage: "Add as file {next} of {name}" }, { next: target.images.length + 1, name: target.name })
            : target
            ? intl.formatMessage({ id: "elements.add_as.add_to", defaultMessage: "Add to {name}" }, { name: target.name })
            : intl.formatMessage({ id: "elements.add_as.add", defaultMessage: "Add file" })}
        </Button>
      </div>
    </div>
  )
}

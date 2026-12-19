"use client"

import { Loader2, Settings } from "lucide-react"
import { useCallback, useEffect, useId, useState } from "react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Hint } from "@/components/ui/tooltip"
import { apiErrorText } from "@/lib/apiErrorText"
import {
  getLibrarySettings,
  getRetention,
  retentionPreview,
  saveLibrarySettings,
  saveRetention,
  type MediaImpact,
  type MediaRetention,
  type RetentionKind,
} from "@/services/mediaLibrary"

import { ImpactSummary } from "./ImpactSummary"
import { useLibraryFolders } from "./useLibraryFolders"

/** Each period's choices in days, never (0) last; the back end's `*RetentionDays`. */
const CHOICES: Record<RetentionKind, number[]> = {
  drafts: [7, 30, 90, 0],
  published: [7, 30, 90, 0],
  library: [30, 90, 180, 365, 0],
}

/** A shorter period (or one where there was none) deletes files now: it shows what first. */
const shortens = (from: number, to: number) => to !== 0 && (from === 0 || to < from)

interface RowProps {
  kind: RetentionKind
  label: string
  value: number
  onSaved: (next: MediaRetention) => void
}

/** One period: its select, and before a shorter one applies, what it deletes now. */
function RetentionRow({ kind, label, value, onSaved }: RowProps) {
  const intl = useIntl()
  const labelId = useId()
  const [proposed, setProposed] = useState<number | null>(null)
  const [impact, setImpact] = useState<MediaImpact | null>(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)

  async function change(next: number) {
    setBusy(true)
    setError("")
    try {
      if (shortens(value, next) && proposed !== next) {
        setImpact(await retentionPreview(kind, next))
        setProposed(next)
      } else {
        const saved = await saveRetention({ [kind]: next })
        setProposed(null)
        setImpact(null)
        onSaved(saved)
      }
    } catch (err) {
      setError(apiErrorText(err, intl) || intl.formatMessage({ id: "media_settings.save_failed", defaultMessage: "Couldn't save this setting. Try again." }))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2" data-testid={`media-retention-${kind}`}>
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
        <span id={labelId} className="text-sm">{label}</span>
        <Select value={String(proposed ?? value)} disabled={busy} onValueChange={(next) => void change(Number(next))}>
          <SelectTrigger size="sm" className="w-auto min-w-28" aria-labelledby={labelId}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {CHOICES[kind].map((days) => (
              <SelectItem key={days} value={String(days)}>
                {days
                  ? intl.formatMessage({ id: "media_storage.days", defaultMessage: "{days} days" }, { days })
                  : intl.formatMessage({ id: "media_storage.never", defaultMessage: "Never" })}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {impact && proposed !== null && (
        <div className="space-y-2 rounded-lg bg-muted p-3">
          <ImpactSummary impact={impact} />
          <div className="flex gap-2">
            <Button size="sm" disabled={busy} onClick={() => void change(proposed)}>
              {intl.formatMessage({ id: "media_storage.apply_cleanup", defaultMessage: "Apply cleanup setting" })}
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => { setImpact(null); setProposed(null) }}>
              {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
            </Button>
          </div>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    </div>
  )
}

const ROOT = "root"

/** Where new files from posts, chat, AI and the API land: General or a folder, saved on change. */
function DefaultFolderRow({ open }: { open: boolean }) {
  const intl = useIntl()
  const labelId = useId()
  const folders = useLibraryFolders(open)
  const [value, setValue] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!open) return
    let current = true
    getLibrarySettings().then(
      (settings) => { if (current) setValue(settings.default_folder_id ?? ROOT) },
      (err: unknown) => { if (current) setError(apiErrorText(err, intl) || intl.formatMessage({ id: "media_settings.load_failed", defaultMessage: "Couldn't load your media settings." })) },
    )
    return () => { current = false }
  }, [open, intl])

  async function change(next: string) {
    const before = value
    setValue(next)
    setBusy(true)
    setError("")
    try {
      const saved = await saveLibrarySettings({ default_folder_id: next === ROOT ? null : next })
      setValue(saved.default_folder_id ?? ROOT)
    } catch (err) {
      setValue(before)
      setError(apiErrorText(err, intl) || intl.formatMessage({ id: "media_settings.save_failed", defaultMessage: "Couldn't save this setting. Try again." }))
    } finally {
      setBusy(false)
    }
  }

  const rootName = intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })
  return (
    <div className="space-y-2" data-testid="media-default-folder">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
        <span id={labelId} className="text-sm">
          {intl.formatMessage({ id: "media_settings.default_folder", defaultMessage: "Save new files from posts, chat and AI to:" })}
        </span>
        <Select value={value ?? undefined} disabled={busy || value === null || !folders.ready} onValueChange={(next) => void change(next)}>
          <SelectTrigger size="sm" className="w-auto max-w-56 min-w-28" aria-labelledby={labelId}>
            <SelectValue placeholder={rootName} />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ROOT}>{rootName}</SelectItem>
            {folders.entries.map(({ folder, depth }) => (
              <SelectItem key={folder.id} value={folder.id} style={{ paddingInlineStart: 8 + (Math.min(depth, 5) + 1) * 12 }}>
                <span className="truncate">{folder.name}</span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    </div>
  )
}

interface DialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** A period changed: the files' delete dates moved. */
  onChanged: () => void
}

/** "Media settings": when files are deleted automatically — post files (drafts, published) and library files. */
export function MediaSettingsDialog({ open, onOpenChange, onChanged }: DialogProps) {
  const intl = useIntl()
  const [periods, setPeriods] = useState<MediaRetention | null>(null)
  const [loadError, setLoadError] = useState("")

  const load = useCallback(() => {
    getRetention().then((next) => {
      setLoadError("")
      setPeriods(next)
    }).catch((err) => {
      setLoadError(apiErrorText(err, intl) || intl.formatMessage({ id: "media_settings.load_failed", defaultMessage: "Couldn't load your media settings." }))
    })
  }, [intl])

  useEffect(() => {
    if (open) load()
  }, [open, load])

  const saved = (next: MediaRetention) => {
    setPeriods(next)
    onChanged()
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg" aria-describedby={undefined} data-testid="media-settings-dialog">
        <DialogHeader>
          <DialogTitle>{intl.formatMessage({ id: "media_settings.title", defaultMessage: "Media settings" })}</DialogTitle>
        </DialogHeader>
        {!periods ? (
          loadError ? (
            <div className="flex flex-wrap items-center gap-2 text-sm" role="alert">
              <span className="text-danger">{loadError}</span>
              <Button variant="outline" size="sm" onClick={load}>
                {intl.formatMessage({ id: "media_library.retry", defaultMessage: "Try again" })}
              </Button>
            </div>
          ) : (
            <div className="flex justify-center py-6 text-dim">
              <Loader2 className="size-5 animate-spin" aria-label={intl.formatMessage({ id: "media_library.loading", defaultMessage: "Loading" })} />
            </div>
          )
        ) : (
          <div className="space-y-6">
            <section className="space-y-3" aria-labelledby="media-settings-where">
              <h3 id="media-settings-where" className="text-sm font-semibold">
                {intl.formatMessage({ id: "media_settings.new_files", defaultMessage: "New files" })}
              </h3>
              <DefaultFolderRow open={open} />
            </section>
            <section className="space-y-3" aria-labelledby="media-settings-posts">
              <h3 id="media-settings-posts" className="text-sm font-semibold">
                {intl.formatMessage({ id: "media_settings.post_files", defaultMessage: "Files attached to posts" })}
              </h3>
              <RetentionRow kind="drafts" value={periods.drafts} onSaved={saved}
                label={intl.formatMessage({ id: "media_settings.drafts_after", defaultMessage: "Delete after a draft sits unedited for" })} />
              <RetentionRow kind="published" value={periods.published} onSaved={saved}
                label={intl.formatMessage({ id: "media_settings.published_after", defaultMessage: "Delete after a post is published" })} />
              <p className="text-sm text-dim">
                {intl.formatMessage({
                  id: "media_settings.post_files_hint",
                  defaultMessage: "Published also covers failed and deleted posts and chat files. Scheduled posts, repeats and posts being sent always keep their files. A file deleted from a draft is removed from it.",
                })}
              </p>
            </section>
            <section className="space-y-3" aria-labelledby="media-settings-library">
              <h3 id="media-settings-library" className="text-sm font-semibold">
                {intl.formatMessage({ id: "media_settings.library_files", defaultMessage: "Uploads and AI images not in any post" })}
              </h3>
              <RetentionRow kind="library" value={periods.library} onSaved={saved}
                label={intl.formatMessage({ id: "media_settings.library_after", defaultMessage: "Delete them after" })} />
              <p className="text-sm text-dim">
                {intl.formatMessage({
                  id: "media_settings.library_hint",
                  defaultMessage: "Files you uploaded or generated with AI that aren't attached to any post. Counts from the upload or the last time a post used the file.",
                })}
              </p>
            </section>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

/** `?settings=1` (a post's "Change them in Media" link) opens the dialog once; a reload must not reopen it. */
function settingsParam(): boolean {
  // Mounted only once the library loaded on the client, so `window` is there.
  return typeof window !== "undefined" && new URL(window.location.href).searchParams.get("settings") === "1"
}

function dropSettingsParam(): void {
  const url = new URL(window.location.href)
  if (!url.searchParams.has("settings")) return
  url.searchParams.delete("settings")
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`)
}

/** The Media page's gear: opens Media settings. */
export function MediaSettingsButton({ onChanged, className }: { onChanged: () => void; className?: string }) {
  const intl = useIntl()
  const [open, setOpen] = useState(settingsParam)
  useEffect(dropSettingsParam, [])
  const label = intl.formatMessage({ id: "media_settings.open", defaultMessage: "Media settings" })
  return (
    <>
      <Hint content={label}>
        <Button variant="outline" size="icon" className={className} aria-label={label} onClick={() => setOpen(true)}
          data-testid="media-settings-button">
          <Settings className="size-4" aria-hidden />
        </Button>
      </Hint>
      <MediaSettingsDialog open={open} onOpenChange={setOpen} onChanged={onChanged} />
    </>
  )
}

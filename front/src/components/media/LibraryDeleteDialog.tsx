"use client"

import { useEffect, useState } from "react"
import { deletionImpact, type MediaImpact } from "@/services/mediaLibrary"
import { ImpactSummary } from "./ImpactSummary"
import { apiErrorText } from "@/lib/apiErrorText"
import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { buttonVariants } from "@/components/ui/button"

import type { DeleteAsk } from "./useLibraryDelete"
import { Hint } from "@/components/ui/tooltip"

interface Props {
  ask: DeleteAsk | null
  busy: boolean
  onCancel: () => void
  /** `held`: the dialog named elements or skills that lose a file. */
  onConfirm: (held: boolean) => void
}

/** How many in-use files the dialog names before "and N more". */
const NAMED = 5

/**
 * The confirm every delete passes. It says plainly which files are in posts
 * and reports the posts, chats, elements and skills that will lose access.
 */
export function LibraryDeleteDialog({ ask, busy, onCancel, onConfirm }: Props) {
  const intl = useIntl()
  const [preview, setPreview] = useState<{ ask: DeleteAsk; impact?: MediaImpact; error?: string } | null>(null)
  useEffect(() => {
    if (!ask) return
    let active = true
    deletionImpact(ask.assets.map(a => a.id)).then(impact => {
      if (active) setPreview({ ask, impact })
    }).catch(error => {
      if (active) setPreview({ ask, error: apiErrorText(error, intl) || intl.formatMessage({ id: "media_storage.load_failed", defaultMessage: "Couldn't load your library space" }) })
    })
    return () => { active = false }
  }, [ask, intl])
  const assets = ask?.assets ?? []
  const inUseStage = ask?.stage === "in_use"
  const postsOf = (id: string, fallback: number) => ask?.posts[id] ?? fallback
  const inPosts = assets.filter((asset) => postsOf(asset.id, asset.used_in_posts) > 0)
  const inElements = preview?.ask === ask && Boolean(preview?.impact?.elements?.length)
  const inSkills = preview?.ask === ask && Boolean(preview?.impact?.skills?.length)
  const single = assets.length === 1 ? assets[0] : null

  const title = inUseStage && !inPosts.length && ask?.inSkills
    ? ask.inElements
      ? intl.formatMessage(
          { id: "media_library.in_use_title_element_skills", defaultMessage: "{count, plural, one {This file is in your elements or skills} other {These files are in your elements or skills}}" },
          { count: assets.length },
        )
      : intl.formatMessage(
          { id: "media_library.in_use_title_skills", defaultMessage: "{count, plural, one {This file is a skill cover} other {These files are skill covers}}" },
          { count: assets.length },
        )
    : inUseStage && !inPosts.length
    ? intl.formatMessage(
        { id: "media_library.in_use_title_element", defaultMessage: "{count, plural, one {This file is in your elements} other {These files are in your elements}}" },
        { count: assets.length },
      )
    : inUseStage
    ? intl.formatMessage(
        { id: "media_library.in_use_title_count", defaultMessage: "{count, plural, one {This file is in posts} other {These files are in posts}}" },
        { count: assets.length },
      )
    : single
      ? intl.formatMessage({ id: "media_library.delete_title_one", defaultMessage: "Delete {name}?" }, { name: single.file_name })
      : intl.formatMessage(
          { id: "media_library.delete_title_many", defaultMessage: "Delete {count, plural, one {# file} other {# files}}?" },
          { count: assets.length },
        )

  return (
    <AlertDialog open={ask !== null} onOpenChange={(next) => !next && onCancel()}>
      <AlertDialogContent data-testid="library-delete-dialog">
        <AlertDialogHeader>
          <AlertDialogTitle className="[overflow-wrap:anywhere]">{title}</AlertDialogTitle>
          <AlertDialogDescription>
            {single && inPosts.length
              ? intl.formatMessage(
                  {
                    id: "media_library.in_use_body",
                    defaultMessage:
                      "{count, plural, one {It is in # post.} other {It is in # posts.}} Deleting it removes the attachment from those posts.",
                  },
                  { count: postsOf(single.id, single.used_in_posts) },
                )
              : inPosts.length
                ? intl.formatMessage(
                    {
                      id: "media_library.in_use_body_many",
                      defaultMessage:
                        "{count, plural, one {# file is in posts.} other {# files are in posts.}} Deleting them removes those attachments from the posts.",
                    },
                    { count: inPosts.length },
                  )
                : inElements && inSkills
                  ? intl.formatMessage({ id: "media_library.in_use_body_element_skills", defaultMessage: "Deleting also removes it from your elements and skill covers." })
                : inSkills
                  ? intl.formatMessage({ id: "media_library.in_use_body_skills", defaultMessage: "Deleting also removes it from your skill covers." })
                : inElements
                  ? intl.formatMessage({ id: "media_library.in_use_body_element", defaultMessage: "Deleting also removes it from your elements." })
                  : intl.formatMessage({ id: "media_library.delete_body", defaultMessage: "This can't be undone." })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {preview?.ask === ask && preview?.impact && <ImpactSummary impact={preview.impact} />}
        {preview?.ask === ask && preview?.error && <p role="alert">{preview.error}</p>}
        {!single && inPosts.length > 0 && (
          <ul className="flex flex-col gap-0.5 text-sm" data-testid="library-delete-in-use">
            {inPosts.slice(0, NAMED).map((asset) => (
              <li key={asset.id} className="flex min-w-0 justify-between gap-3">
                <Hint content={asset.file_name} clipped>
                  <span className="truncate">{asset.file_name}</span>
                </Hint>
                <span className="shrink-0 text-dim">
                  {intl.formatMessage(
                    { id: "media_library.used_in", defaultMessage: "{count, plural, one {in # post} other {in # posts}}" },
                    { count: postsOf(asset.id, asset.used_in_posts) },
                  )}
                </span>
              </li>
            ))}
            {inPosts.length > NAMED && (
              <li className="text-dim">
                {intl.formatMessage({ id: "media_library.and_more", defaultMessage: "and {count} more" }, { count: inPosts.length - NAMED })}
              </li>
            )}
          </ul>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel>{intl.formatMessage({ id: "media_library.keep", defaultMessage: "Keep it" })}</AlertDialogCancel>
          <AlertDialogAction
            className={buttonVariants({ variant: "danger" })}
            onClick={(e) => {
              e.preventDefault()
              onConfirm(inElements || inSkills)
            }}
            disabled={busy || !preview?.impact || preview.ask !== ask}
          >
            {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {inPosts.length || inElements || inSkills
              ? intl.formatMessage({ id: "media_library.delete_anyway", defaultMessage: "Delete from library" })
              : intl.formatMessage({ id: "media_library.confirm_delete", defaultMessage: "Delete" })}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

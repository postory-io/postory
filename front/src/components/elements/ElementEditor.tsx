"use client"

import { useEffect, useMemo, useState } from "react"
import { useIntl } from "react-intl"

import { useElements } from "@/hooks/useElements"
import { useSkills } from "@/hooks/useSkills"
import type { Element, ElementDraft } from "@/types/elements"

import { ElementDeleteDialog } from "./ElementDeleteDialog"
import { ElementForm } from "./ElementForm"
import { toastElementSaved } from "./elementSaved"

/**
 * An element's own form, opened where it is named — an `@element` preview's Edit ("…"):
 * save, or delete through its confirm. Mount it only while `item` is
 * set: it reads the user's elements and skills for the form's links and commands. By `id` alone (a chat photo's
 * Edit element) it opens once the list has it, and closes if the element is gone.
 */
export function ElementEditor({ item, id = item?.id, onClose }: { item?: Element; id?: string; onClose: () => void }) {
  const intl = useIntl()
  const { items, loaded, update, remove } = useElements()
  const { skills } = useSkills()
  const onSkills = useMemo(() => skills.filter((skill) => skill.enabled), [skills])
  const takenSlugs = useMemo(() => new Set(items.map((one) => one.slug)), [items])
  const [deleting, setDeleting] = useState<Element | null>(null)
  // The latest copy once the list has it (a link the form shows by id).
  const current = items.find((one) => one.id === id) ?? item ?? null
  const missing = loaded && !current
  useEffect(() => { if (missing) onClose() }, [missing, onClose])
  if (!current) return null

  const save = async (draft: ElementDraft) => {
    toastElementSaved(intl, current, await update(current.id, draft))
    onClose()
  }

  return (
    // Its submits stay here: a host's form (the composer) may be an ancestor in React's tree.
    <div className="contents" onSubmit={(event) => event.stopPropagation()}>
      <ElementForm
        open
        onOpenChange={(open) => { if (!open) onClose() }}
        item={current}
        skills={onSkills}
        takenSlugs={takenSlugs}
        elements={items}
        onSubmit={save}
        onDelete={() => setDeleting(current)}
      />
      <ElementDeleteDialog
        item={deleting}
        skills={skills}
        onClose={() => setDeleting(null)}
        onDelete={async (one) => {
          await remove(one.id)
          onClose()
        }}
      />
    </div>
  )
}

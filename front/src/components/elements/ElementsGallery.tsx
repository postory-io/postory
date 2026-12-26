"use client"

import { useMemo, useRef, useState } from "react"
import Link from "next/link"
import { Plus, RotateCw, SearchX, Settings2, X } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { ElementsIcon } from "@/components/layout/app-nav"
import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import { useAccessState } from "@/hooks/useAccessState"
import { announceElementsChanged } from "@/hooks/useElements"
import { useIsMobile } from "@/hooks/useIsMobile"
import { useSkills } from "@/hooks/useSkills"
import { createElement, deleteElement, updateElement } from "@/services/elements"
import type { Element, ElementCategory, ElementDraft } from "@/types/elements"

import { ALL_CATEGORIES, ELEMENT_GRID, ElementFilters, filterElements, type CategoryFilter } from "./ElementFilters"
import { ElementCategoryEmpty } from "./ElementCategoryEmpty"
import { ElementDeleteDialog } from "./ElementDeleteDialog"
import { ElementForm } from "./ElementForm"
import { toastElementSaved, trackElementCreated } from "./elementSaved"
import { ELEMENTS_SETTINGS_PATH } from "./elementText"
import { ElementTile } from "./ElementTile"

/** What the Elements gallery shows and does: an element's `@slug` goes in the message or out of it. */
export interface ElementPanelProps {
  items: Element[]
  isLoading: boolean
  /** The list could not be read: not the same as having none. */
  failed?: boolean
  onRetry?: () => void
  /** The elements the text names now. */
  chosenIds: string[]
  /** In or out of the text; false: refused (no room for the skills its text brings), the host has said why. */
  onToggle: (item: Element) => boolean | void
  /** Picked for a clip (its offer card's references), not for the message being written. */
  forVideo?: boolean
}

/**
 * The composer's Elements gallery, after the Skills one: the categories, a search and a
 * tile per element. A click on a tile puts its `@slug` in the text and closes; its plus puts it in or
 * takes it out and stays, for several. New and Edit open the element's form over it.
 */
export function ElementsGallery({ open, onOpenChange, ...panel }: ElementPanelProps & { open: boolean; onOpenChange: (open: boolean) => void }) {
  const intl = useIntl()
  const searchRef = useRef<HTMLInputElement>(null)
  // The element's form over the gallery: an element (edit), null (new), undefined (closed).
  const [editing, setEditing] = useState<Element | null | undefined>(undefined)
  // A new one opened on a category's tab starts on that category.
  const [startCategory, setStartCategory] = useState<ElementCategory | undefined>(undefined)
  // What the delete dialog asks about (the gallery had no way to delete one).
  const [deleting, setDeleting] = useState<Element | null>(null)
  const { planFirst } = useAccessState()
  const { skills } = useSkills({ enabled: editing !== undefined || deleting !== null })
  const onSkills = useMemo(() => skills.filter((skill) => skill.enabled), [skills])
  const takenSlugs = useMemo(() => new Set(panel.items.map((item) => item.slug)), [panel.items])

  const save = async (draft: ElementDraft) => {
    if (editing) {
      toastElementSaved(intl, editing, await updateElement(editing.id, draft))
    } else {
      const item = await createElement(draft)
      trackElementCreated(item, "settings")
      toast.success(intl.formatMessage({ id: "elements.toast.created", defaultMessage: "Element created" }))
    }
    announceElementsChanged()
    setEditing(undefined)
  }

  const remove = async (item: Element) => {
    await deleteElement(item.id)
    // One in the message leaves it with its tile; deleted from its editor, the editor closes with it.
    if (panel.chosenIds.includes(item.id)) panel.onToggle(item)
    if (editing?.id === item.id) setEditing(undefined)
    announceElementsChanged()
  }

  return (
    // Its submits stay here: a host's form may be an ancestor in React's tree.
    <div className="contents" onSubmit={(event) => event.stopPropagation()}>
      <ResponsiveModal open={open} onOpenChange={onOpenChange} variant="dialog" autoFocus>
        <ResponsiveModalContent
          data-testid="elements-gallery"
          className="h-[92dvh] max-h-[92dvh] sm:max-w-5xl md:h-[min(832px,94vh)] md:max-h-[94vh]"
          classNameWrapperMobile="flex min-h-0 flex-1 flex-col overflow-hidden px-0 pb-0"
          // Escape in the open search closes the search (ElementFilters), never the gallery.
          onEscapeKeyDown={(event) => {
            const target = event.target
            if (target instanceof HTMLInputElement && target.type === "search") event.preventDefault()
          }}
        >
          <GalleryBody
            {...panel}
            searchRef={searchRef}
            onEdit={(item, category) => {
              if (!item && planFirst()) return
              setStartCategory(category)
              setEditing(item)
            }}
            onDelete={setDeleting}
            onDone={() => onOpenChange(false)}
          />
        </ResponsiveModalContent>
      </ResponsiveModal>
      <ElementForm
        open={editing !== undefined}
        onOpenChange={(next) => { if (!next) setEditing(undefined) }}
        item={editing ?? null}
        start={startCategory ? { category: startCategory } : undefined}
        skills={onSkills}
        takenSlugs={takenSlugs}
        elements={panel.items}
        onSubmit={save}
        onDelete={editing ? () => setDeleting(editing) : undefined}
      />
      <ElementDeleteDialog item={deleting} skills={skills} onClose={() => setDeleting(null)} onDelete={remove} />
    </div>
  )
}

interface GalleryBodyProps extends ElementPanelProps {
  searchRef: React.RefObject<HTMLInputElement | null>
  onEdit: (item: Element | null, category?: ElementCategory) => void
  onDelete: (item: Element) => void
  onDone: () => void
}

/** What the gallery holds; mounted with it, so each opening starts on every element. */
function GalleryBody({ items, isLoading, failed, onRetry, chosenIds, onToggle, forVideo, searchRef, onEdit, onDelete, onDone }: GalleryBodyProps) {
  const intl = useIntl()
  const isMobile = useIsMobile()
  const [query, setQuery] = useState("")
  const [category, setCategory] = useState<CategoryFilter>(ALL_CATEGORIES)
  const [focused, setFocused] = useState(0)
  const cards = useRef<Array<HTMLButtonElement | null>>([])
  const grid = useRef<HTMLDivElement>(null)

  const shown = filterElements(items, category, query)
  const chosen = chosenIds.map((id) => items.find((item) => item.id === id)).filter((item): item is Element => !!item)
  const tabStop = Math.min(focused, shown.length - 1)

  const onCardKey = (event: React.KeyboardEvent, index: number) => {
    const columns = grid.current ? getComputedStyle(grid.current).gridTemplateColumns.split(" ").length : 1
    const step: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: columns, ArrowUp: -columns }
    const next = event.key === "Home" ? 0 : event.key === "End" ? shown.length - 1 : event.key in step ? index + step[event.key] : null
    if (next === null) return
    event.preventDefault()
    if (next < 0 || next >= shown.length) return
    setFocused(next)
    cards.current[next]?.focus()
  }

  const doneRef = useRef<HTMLButtonElement>(null)
  /** Where the focus goes when its button is gone: the open search, else Done. */
  const refocus = () => (searchRef.current ?? doneRef.current)?.focus()
  /** A chosen element taken out by its chip: the chip is gone. */
  const takeOut = (item: Element) => {
    onToggle(item)
    refocus()
  }
  const showAll = () => {
    setQuery("")
    setCategory(ALL_CATEGORIES)
    refocus()
  }

  const newButton = (
    <Button type="button" variant="outline" size="sm" onClick={() => onEdit(null, category === ALL_CATEGORIES ? undefined : category)} data-testid="elements-gallery-new" className="h-9 max-md:h-11">
      <Plus className="size-4" aria-hidden />
      {intl.formatMessage({ id: "elements.new", defaultMessage: "New element" })}
    </Button>
  )

  return (
    <>
      <ResponsiveModalHeader className="shrink-0 gap-1 px-4 pb-0 pt-2 text-left md:px-7 md:pr-14 md:pt-6">
        <ResponsiveModalTitle className="font-display text-xl font-title tracking-tight md:text-2xl">
          {intl.formatMessage({ id: "settings.tabs.elements", defaultMessage: "Elements" })}
        </ResponsiveModalTitle>
        <ResponsiveModalDescription>
          {intl.formatMessage({ id: "elements.gallery.description", defaultMessage: "Pick what this message uses, or type @ and its name." })}
        </ResponsiveModalDescription>
      </ResponsiveModalHeader>

      {items.length > 0 && (
        <ElementFilters
          category={category}
          onCategory={setCategory}
          query={query}
          onQuery={setQuery}
          searchRef={searchRef}
          className="shrink-0 px-4 pb-3 pt-4 md:px-7"
        >
          {newButton}
        </ElementFilters>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-5 pt-1 md:px-7" data-vaul-no-drag>
        {items.length === 0 ? (
          isLoading ? <LoadingTiles /> : failed ? (
            <EmptyState
              icon={ElementsIcon}
              size="compact"
              title={intl.formatMessage({ id: "elements.load_failed", defaultMessage: "Couldn’t load your elements" })}
              action={onRetry && (
                <Button type="button" variant="outline" onClick={onRetry} data-testid="elements-gallery-retry">
                  <RotateCw className="size-4" aria-hidden />
                  {intl.formatMessage({ id: "elements.retry", defaultMessage: "Retry" })}
                </Button>
              )}
              className="mt-4"
              data-testid="elements-gallery-failed"
            />
          ) : (
            <EmptyState
              icon={ElementsIcon}
              size="compact"
              title={intl.formatMessage({ id: "elements.empty_title", defaultMessage: "No elements yet" })}
              description={intl.formatMessage({ id: "elements.empty_description", defaultMessage: "Your characters, products, places, brand, voices and texts, saved once. Type @ and a name in any chat to put one in a post, image or video." })}
              action={newButton}
              className="mt-4"
              data-testid="elements-gallery-empty"
            />
          )
        ) : shown.length === 0 && !query.trim() && category !== ALL_CATEGORIES ? (
          <ElementCategoryEmpty category={category} onNew={() => onEdit(null, category)} data-testid="elements-gallery-category-empty" />
        ) : shown.length === 0 ? (
          <EmptyState
            icon={SearchX}
            size="compact"
            title={intl.formatMessage({ id: "elements.no_match", defaultMessage: "Nothing matches “{query}”" }, { query: query.trim() })}
            action={(
              <Button type="button" variant="outline" onClick={showAll}>
                {intl.formatMessage({ id: "elements.show_all", defaultMessage: "Show all elements" })}
              </Button>
            )}
            data-testid="elements-gallery-no-match"
          />
        ) : (
          <div
            ref={grid}
            role="group"
            aria-label={intl.formatMessage({ id: "elements.menu.label", defaultMessage: "Your elements" })}
            className={ELEMENT_GRID}
            data-testid="element-options"
          >
            {shown.map((item, index) => (
              <ElementTile
                key={item.id}
                item={item}
                mode="pick"
                on={chosenIds.includes(item.id)}
                // One already in stays in; refused (no room, said by the host) the gallery stays.
                onPick={() => { if (chosenIds.includes(item.id) || onToggle(item) !== false) onDone() }}
                onToggle={() => onToggle(item)}
                onEdit={() => onEdit(item)}
                onDelete={() => onDelete(item)}
                buttonRef={(node) => { cards.current[index] = node }}
                tabIndex={index === tabStop ? 0 : -1}
                onFocus={() => setFocused(index)}
                onKeyDown={(event) => onCardKey(event, index)}
              />
            ))}
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-x-4 gap-y-2 border-t border-line2 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] md:px-7 md:py-4">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
          <span className="mr-1 whitespace-nowrap text-[13px] tabular-nums text-dim" role="status" data-testid="elements-gallery-count">
            {forVideo
              ? intl.formatMessage({ id: "elements.gallery.count_video", defaultMessage: "{count, plural, =0 {None in this video} other {# in this video}}" }, { count: chosen.length })
              : intl.formatMessage({ id: "elements.gallery.count", defaultMessage: "{count, plural, =0 {None in this message} one {# in this message} other {# in this message}}" }, { count: chosen.length })}
          </span>
          {!isMobile && chosen.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => takeOut(item)}
              aria-label={intl.formatMessage({ id: "elements.gallery.take_out", defaultMessage: "Take out {name}" }, { name: item.name })}
              className="tap-target inline-flex h-7 max-w-40 cursor-pointer items-center gap-1 rounded-full bg-spot/15 pl-2.5 pr-1.5 text-xs text-ink outline-none transition-colors hover:bg-spot/30 focus-visible:ring-2 focus-visible:ring-ring"
            >
              <span className="truncate">@{item.slug}</span>
              <X className="size-3.5 shrink-0 text-dim" aria-hidden />
            </button>
          ))}
        </div>
        <Link href={ELEMENTS_SETTINGS_PATH} className="tap-target inline-flex min-h-9 shrink-0 items-center gap-1.5 text-[13px] text-dim hover:text-ink max-md:min-h-11">
          <Settings2 className="size-3.5" aria-hidden />
          {intl.formatMessage({ id: "chat.toolbar.manage_elements", defaultMessage: "Manage elements" })}
        </Link>
        <Button ref={doneRef} type="button" variant="accent" size="sm" onClick={onDone} data-testid="elements-gallery-done" className="h-9 max-md:h-11">
          {intl.formatMessage({ id: "elements.gallery.done", defaultMessage: "Done" })}
        </Button>
      </div>
    </>
  )
}

function LoadingTiles() {
  const intl = useIntl()
  return (
    <div role="status" className={`${ELEMENT_GRID} pt-4`}>
      <span className="sr-only">{intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}</span>
      {[0, 1, 2].map((n) => (
        <div key={n} aria-hidden className="overflow-hidden rounded-2xl border border-line2">
          <div className="aspect-[4/3] w-full animate-pulse bg-muted" />
          <div className="flex h-[76px] flex-col gap-2 p-4">
            <div className="h-4 w-1/2 animate-pulse rounded bg-muted" />
            <div className="h-3 w-1/3 animate-pulse rounded bg-muted" />
          </div>
        </div>
      ))}
    </div>
  )
}

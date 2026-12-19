"use client"

import { useId, useRef, useState, type Ref } from "react"
import { Search } from "lucide-react"
import { useIntl } from "react-intl"

import { SegmentGroup } from "@/components/chat/composer/settings"
import { SearchField } from "@/components/chat/composer/settings/SearchField"
import { Button } from "@/components/ui/button"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import { ELEMENT_CATEGORIES, type Element, type ElementCategory } from "@/types/elements"

import { CATEGORY_ICON, categoryCopy } from "./elementCategories"
import { searchElements } from "./elementText"

export const ALL_CATEGORIES = "all"
export type CategoryFilter = ElementCategory | typeof ALL_CATEGORIES

/** The items of the category (all: every one) whose name, command or text holds the words. */
export function filterElements(items: Element[], category: CategoryFilter, query: string): Element[] {
  return searchElements(items, query).filter((item) => category === ALL_CATEGORIES || item.category === category)
}

/** One grid for both galleries: one column on a phone, up to three. */
export const ELEMENT_GRID = "grid grid-cols-1 gap-4 min-[480px]:grid-cols-2 min-[900px]:grid-cols-3"

/**
 * A gallery's category tabs (All, then each category with its glyph), a search icon and the host's
 * button in one row; the search opens on its own row under them, full width and focused (
 * a field squeezed beside the tabs cut "Text" off). Escape, or leaving it empty, closes it.
 */
export function ElementFilters({ category, onCategory, query, onQuery, searchRef, className, children }: {
  category: CategoryFilter
  onCategory: (category: CategoryFilter) => void
  query: string
  onQuery: (query: string) => void
  searchRef?: Ref<HTMLInputElement>
  className?: string
  /** After the search icon (the gallery's New element). */
  children?: React.ReactNode
}) {
  const intl = useIntl()
  const [searching, setSearching] = useState(!!query)
  const toggleRef = useRef<HTMLButtonElement>(null)
  const searchId = useId()
  const label = intl.formatMessage({ id: "elements.search", defaultMessage: "Search elements" })
  const close = (refocus: boolean) => {
    onQuery("")
    setSearching(false)
    if (refocus) toggleRef.current?.focus()
  }
  return (
    <div className={cn("flex flex-col gap-3", className)}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
        <div className="-mx-1 min-w-0 overflow-x-auto px-1 max-md:w-full md:flex-1">
          {/* No tab is narrower than its glyph and word: they share spare room, and a phone scrolls the row. */}
          <div className="w-max min-w-full">
            <SegmentGroup
              aria-label={intl.formatMessage({ id: "elements.gallery.category", defaultMessage: "Category" })}
              columns={7}
              className="grid-cols-[repeat(7,auto)] [&>button]:px-2"
              options={[
                { value: ALL_CATEGORIES, label: intl.formatMessage({ id: "elements.gallery.all", defaultMessage: "All" }) },
                ...ELEMENT_CATEGORIES.map((value) => {
                  const Icon = CATEGORY_ICON[value]
                  return { value, label: categoryCopy(intl, value).label, icon: <Icon className="size-3.5" aria-hidden /> }
                }),
              ]}
              value={category}
              onChange={(next) => onCategory(next as CategoryFilter)}
              data-testid="element-categories"
            />
          </div>
        </div>
        <Hint content={label}>
          <Button
            ref={toggleRef}
            type="button"
            variant="outline"
            size="icon"
            aria-label={label}
            aria-expanded={searching}
            aria-controls={searching ? searchId : undefined}
            onClick={() => (searching ? close(false) : setSearching(true))}
            className="size-9 text-dim hover:text-ink aria-expanded:bg-seg-on aria-expanded:text-ink aria-expanded:shadow-seg-on max-md:size-11"
            data-testid="element-search-toggle"
          >
            <Search className="size-4" aria-hidden />
          </Button>
        </Hint>
        {children}
      </div>
      {searching && (
        <div
          id={searchId}
          onKeyDownCapture={(event) => {
            if (event.key !== "Escape") return
            event.preventDefault()
            event.stopPropagation()
            close(true)
          }}
          onBlur={(event) => {
            if (!query.trim() && event.relatedTarget !== toggleRef.current) close(false)
          }}
        >
          <SearchField ref={searchRef} value={query} onChange={onQuery} label={label} autoFocus data-testid="element-search" />
        </div>
      )}
    </div>
  )
}

"use client"

import { Check, Copy, Images, MoreHorizontal, Pencil, Plus, Trash2 } from "lucide-react"
import { useIntl } from "react-intl"

import { AudioTilePlay } from "@/components/media/audio"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import type { Element } from "@/types/elements"

import { CATEGORY_ICON, categoryCopy } from "./elementCategories"
import { ElementCover } from "./ElementCover"

/** Settings: the tile edits; its ⋯ holds Duplicate and Delete. */
interface ManageProps {
  mode: "manage"
  onEdit: () => void
  onDuplicate: () => void
  onDelete: () => void
  /** False at the cap: a copy would not fit. */
  canDuplicate: boolean
}

/** The composer's gallery: the tile puts `@slug` in the message and closes, its plus toggles it and stays; edit and delete on hover. */
interface PickProps {
  mode: "pick"
  on: boolean
  onPick: () => void
  onToggle: () => void
  onEdit: () => void
  onDelete: () => void
  /** The tile's own button, for the grid's roving focus. */
  buttonRef: (node: HTMLButtonElement | null) => void
  tabIndex: 0 | -1
  onFocus: () => void
  onKeyDown: (event: React.KeyboardEvent) => void
}

type ElementTileProps = { item: Element } & (ManageProps | PickProps)

/** Shown on hover or focus, always where nothing hovers. */
const REVEAL = "opacity-0 transition-opacity group-hover/el:opacity-100 group-focus-within/el:opacity-100 has-[[data-state=open]]:opacity-100 data-[state=open]:opacity-100 [@media(hover:none)]:opacity-100"

/**
 * One element in a gallery (Settings → Elements and the composer's, after the Skills gallery): its
 * cover — the first file, or the text of a text element — with its category, its name and `@slug`.
 */
export function ElementTile(props: ElementTileProps) {
  const { item } = props
  const intl = useIntl()
  const category = categoryCopy(intl, item.category)
  const Icon = CATEGORY_ICON[item.category]
  const pick = props.mode === "pick" ? props : null
  const on = pick?.on ?? false
  const files = item.images.length
  // A voice's sample plays on its tile, its control above the tile's own button.
  const first = item.images[0]
  const sample = first?.mediaType === "audio" && first.available && first.url ? { ...first, url: first.url } : null
  const editLabel = intl.formatMessage({ id: "elements.edit_named", defaultMessage: "Edit {name}" }, { name: item.name })
  const deleteLabel = intl.formatMessage({ id: "elements.delete_named", defaultMessage: "Delete {name}" }, { name: item.name })

  return (
    <div
      data-testid="element-tile"
      data-category={item.category}
      data-state={on ? "on" : "off"}
      className={cn(
        "group/el relative min-w-0 overflow-hidden rounded-2xl border bg-card shadow-card transition-[border-color,box-shadow]",
        on ? "border-spot-text ring-1 ring-spot-text" : "border-line2 hover:border-line",
        "has-[[data-main]:focus-visible]:ring-2 has-[[data-main]:focus-visible]:ring-ring",
      )}
    >
      <ElementCover item={item} className="aspect-[4/3] w-full" />
      <div className={cn("flex min-w-0 flex-col px-4 pb-3.5 pt-3", pick ? "pr-20" : "pr-12")}>
        <h3 className="truncate text-[15px] font-medium leading-6 text-ink">{item.name}</h3>
        <p className="truncate font-mono text-xs leading-5 text-faint">@{item.slug}</p>
        <ElementLinksLine item={item} />
      </div>
      {/* The tile itself: pick (the gallery) or edit (Settings). */}
      <button
        ref={pick?.buttonRef}
        type="button"
        data-main=""
        aria-label={pick ? `${item.name}, ${category.label}, @${item.slug}` : editLabel}
        tabIndex={pick?.tabIndex}
        onFocus={pick?.onFocus}
        onKeyDown={pick?.onKeyDown}
        onClick={pick ? pick.onPick : props.mode === "manage" ? props.onEdit : undefined}
        className="absolute inset-0 cursor-pointer rounded-2xl outline-none"
      />
      {sample && (
        <div className="pointer-events-none absolute inset-x-0 top-0 aspect-[4/3]">
          <span className="pointer-events-auto absolute bottom-3 right-3 flex" data-testid="element-tile-play">
            <AudioTilePlay src={sample.url} name={sample.fileName || item.name} durationSeconds={sample.durationSeconds} />
          </span>
        </div>
      )}
      <div className="pointer-events-none absolute left-3 top-3 flex items-center gap-1.5">
        <Badge variant="default" size="sm" data-testid="element-category-chip" className="border-transparent bg-card/90 text-ink">
          <Icon aria-hidden />
          {category.label}
        </Badge>
        {files > 1 && (
          <Badge variant="default" size="sm" className="border-transparent bg-card/90 text-ink" data-testid="element-files-count">
            <Images aria-hidden />
            {intl.formatNumber(files)}
            <span className="sr-only">{intl.formatMessage({ id: "elements.tile.files", defaultMessage: "{count, plural, one {# file} other {# files}}" }, { count: files })}</span>
          </Badge>
        )}
      </div>
      {pick ? (
        <>
          <Hint
            content={on
              ? intl.formatMessage({ id: "elements.gallery.take_off_hint", defaultMessage: "Take out of the message" })
              : intl.formatMessage({ id: "elements.gallery.add_more", defaultMessage: "Add and keep choosing" })}
            tapToOpen={false}
          >
            <button
              type="button"
              role="checkbox"
              aria-checked={on}
              aria-label={intl.formatMessage({ id: "elements.gallery.add_named", defaultMessage: "Add {name}" }, { name: item.name })}
              tabIndex={pick.tabIndex}
              onFocus={pick.onFocus}
              onClick={pick.onToggle}
              data-testid="element-tile-toggle"
              className="group/plus absolute right-1 top-1 flex size-11 cursor-pointer items-center justify-center rounded-full outline-none"
            >
              <span
                aria-hidden
                className={cn(
                  "flex size-7 items-center justify-center rounded-full transition-colors group-focus-visible/plus:ring-2 group-focus-visible/plus:ring-ring",
                  on ? "bg-spot text-spot-ink" : "bg-card/90 text-ink group-hover/plus:bg-spot group-hover/plus:text-spot-ink",
                )}
              >
                {on ? <Check className="size-4" strokeWidth={2.25} /> : <Plus className="size-4" strokeWidth={2.25} />}
              </span>
            </button>
          </Hint>
          <Hint content={editLabel} tapToOpen={false}>
            <button
              type="button"
              onClick={pick.onEdit}
              tabIndex={pick.tabIndex}
              onFocus={pick.onFocus}
              aria-label={editLabel}
              data-testid="element-tile-edit"
              className={cn(
                "tap-target absolute bottom-2.5 right-2.5 flex size-8 cursor-pointer items-center justify-center rounded-lg text-dim outline-none hover:bg-glass-chip hover:text-ink focus-visible:ring-2 focus-visible:ring-ring",
                "[@media(hover:none)]:bottom-1 [@media(hover:none)]:right-1 [@media(hover:none)]:size-11",
                REVEAL,
              )}
            >
              <Pencil className="size-3.5" aria-hidden />
            </button>
          </Hint>
          <Hint content={deleteLabel} tapToOpen={false}>
            <button
              type="button"
              onClick={pick.onDelete}
              tabIndex={pick.tabIndex}
              onFocus={pick.onFocus}
              aria-label={deleteLabel}
              data-testid="element-tile-delete"
              className={cn(
                "tap-target absolute bottom-2.5 right-11 flex size-8 cursor-pointer items-center justify-center rounded-lg text-dim outline-none hover:bg-glass-chip hover:text-destructive focus-visible:ring-2 focus-visible:ring-ring",
                "[@media(hover:none)]:bottom-1 [@media(hover:none)]:right-12 [@media(hover:none)]:size-11",
                REVEAL,
              )}
            >
              <Trash2 className="size-3.5" aria-hidden />
            </button>
          </Hint>
        </>
      ) : props.mode === "manage" ? (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={intl.formatMessage({ id: "elements.tile.more", defaultMessage: "More actions for {name}" }, { name: item.name })}
              data-testid="element-tile-more"
              className={cn("absolute bottom-3 right-2.5 text-dim hover:text-ink [@media(hover:none)]:size-11", REVEAL)}
            >
              <MoreHorizontal className="size-4" aria-hidden />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="min-w-44">
            <DropdownMenuItem onSelect={props.onEdit} data-testid="element-edit">
              <Pencil className="size-4" aria-hidden />
              {intl.formatMessage({ id: "elements.tile.edit", defaultMessage: "Edit" })}
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={props.onDuplicate} disabled={!props.canDuplicate} data-testid="element-duplicate">
              <Copy className="size-4" aria-hidden />
              {intl.formatMessage({ id: "elements.tile.duplicate", defaultMessage: "Duplicate" })}
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="destructive" onSelect={props.onDelete} data-testid="element-delete">
              <Trash2 className="size-4" aria-hidden />
              {intl.formatMessage({ id: "common.delete", defaultMessage: "Delete" })}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </div>
  )
}

/** Who it belongs to, at a glance: a voice's, a place's or a prop's characters; a character's voice and how many places and props. */
function ElementLinksLine({ item }: { item: Element }) {
  const intl = useIntl()
  let line: React.ReactNode = null
  if ((item.category === "location" || item.category === "voice" || item.category === "prop") && item.characters.length > 0) {
    const CharacterIcon = CATEGORY_ICON.character
    line = (
      <span className="flex min-w-0 items-center gap-1">
        <CharacterIcon className="size-3 shrink-0" aria-hidden />
        <span className="truncate">{intl.formatList(item.characters.map((link) => link.name), { type: "conjunction" })}</span>
      </span>
    )
  } else if (item.category === "character" && (item.voice || item.locations.length > 0 || item.props.length > 0)) {
    const VoiceIcon = CATEGORY_ICON.voice
    const PlaceIcon = CATEGORY_ICON.location
    const PropIcon = CATEGORY_ICON.prop
    const places = item.locations.length
    const props = item.props.length
    line = (
      <>
        {item.voice && (
          <span className="flex min-w-0 items-center gap-1">
            <VoiceIcon className="size-3 shrink-0" aria-hidden />
            <span className="truncate">{item.voice.name}</span>
          </span>
        )}
        {places > 0 && (
          <span className="flex shrink-0 items-center gap-1">
            <PlaceIcon className="size-3 shrink-0" aria-hidden />
            {intl.formatMessage({ id: "elements.tile.places", defaultMessage: "{count, plural, one {# place} other {# places}}" }, { count: places })}
          </span>
        )}
        {props > 0 && (
          <span className="flex shrink-0 items-center gap-1">
            <PropIcon className="size-3 shrink-0" aria-hidden />
            {intl.formatMessage({ id: "elements.tile.props", defaultMessage: "{count, plural, one {# prop} other {# props}}" }, { count: props })}
          </span>
        )}
      </>
    )
  }
  if (!line) return null
  return (
    <p className="flex min-w-0 items-center gap-2.5 text-xs leading-5 text-muted-foreground" data-testid="element-tile-links">
      {line}
    </p>
  )
}

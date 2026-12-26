"use client"

import { Check, Pencil, Plus } from "lucide-react"
import { useIntl } from "react-intl"

import { Badge } from "@/components/ui/badge"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import type { Skill } from "@/types/skill"

import { shownSkill } from "./defaultSkillText"
import { SkillCover } from "./SkillCover"
import { SkillKindBadge, skillKindLabel } from "./SkillKindIcon"

interface SkillGalleryCardProps {
  skill: Skill
  on: boolean
  /** Postory applies it with nobody naming it: said by its title. */
  auto: boolean
  /** The card itself: this one skill, and the gallery closes. */
  onPick: () => void
  /** The plus: on or off, the gallery stays for more. */
  onToggle: () => void
  onEdit: () => void
  /** The card's own button, for the grid's roving focus. */
  buttonRef: (node: HTMLButtonElement | null) => void
  tabIndex: 0 | -1
  onFocus: () => void
  onKeyDown: (event: React.KeyboardEvent) => void
}

/** What the card tells only on hover or focus: opened by a short row transition; always open where nothing hovers. */
const REVEAL =
  "grid grid-rows-[0fr] transition-[grid-template-rows] duration-200 ease-out motion-reduce:transition-none " +
  "group-hover/skill:grid-rows-[1fr] group-focus-within/skill:grid-rows-[1fr] [@media(hover:none)]:grid-rows-[1fr]"

/**
 * One skill in the gallery: its cover with its kind, name and one line; on hover
 * or focus the words rise over the cover with the rest — the whole line, its `/command`, and Edit.
 * By its name, Auto where Postory applies it on its own. A click on the card adds the skill and closes
 * the gallery; its plus adds it and stays, for several.
 */
export function SkillGalleryCard({ skill, auto, on, onPick, onToggle, onEdit, buttonRef, tabIndex, onFocus, onKeyDown }: SkillGalleryCardProps) {
  const intl = useIntl()
  const shown = shownSkill(intl, skill)
  const descriptionId = `skill-card-${skill.id}`
  const toggleHint = on
    ? intl.formatMessage({ id: "skills.gallery.take_off_hint", defaultMessage: "Take off" })
    : intl.formatMessage({ id: "skills.gallery.add_more", defaultMessage: "Add and keep choosing" })
  const Mark = on ? Check : Plus
  const autoLabel = intl.formatMessage({ id: "skills.card.auto_badge", defaultMessage: "Auto" })

  return (
    <div
      data-testid="skill-tile"
      data-state={on ? "on" : "off"}
      className={cn(
        "group/skill relative min-w-0 overflow-hidden rounded-2xl border bg-card shadow-card transition-[border-color,box-shadow]",
        on ? "border-spot-text ring-1 ring-spot-text" : "border-line2 hover:border-line",
        "has-[[data-pick]:focus-visible]:ring-2 has-[[data-pick]:focus-visible]:ring-ring",
      )}
    >
      <SkillCover skill={skill} sizes="(min-width: 960px) 320px, (min-width: 560px) 45vw, 92vw" className="aspect-[16/9] w-full" />
      {/* The room the words take at rest; on hover they grow up over the cover. */}
      <div className="h-29 [@media(hover:none)]:h-39" aria-hidden />
      <div className="absolute inset-x-0 bottom-0 flex min-h-29 flex-col gap-1 bg-card px-4 pb-3.5 pt-3 [@media(hover:none)]:min-h-39">
        <div className="flex min-w-0 items-center gap-2">
          <h3 className="min-w-0 truncate text-[15px] font-medium leading-6 text-ink">{shown.name}</h3>
          {auto && <Badge variant="run" size="sm" className="shrink-0" data-testid="skill-tile-auto">{autoLabel}</Badge>}
        </div>
        <p
          id={descriptionId}
          className="line-clamp-3 text-[13px] leading-[19px] text-dim [@media(hover:hover)]:group-hover/skill:line-clamp-5 group-focus-within/skill:line-clamp-5"
        >
          {shown.description}
        </p>
        <div className={cn(REVEAL, "mt-auto")}>
          <div className="min-h-0 overflow-hidden">
            <div className="flex h-8 items-end pr-16">
              <span className="min-w-0 truncate font-mono text-xs leading-5 text-faint">/{skill.slug}</span>
            </div>
          </div>
        </div>
      </div>
      <button
        ref={buttonRef}
        type="button"
        data-pick=""
        aria-label={[shown.name, skillKindLabel(skill.kind, intl), auto && autoLabel].filter(Boolean).join(", ")}
        aria-describedby={skill.description ? descriptionId : undefined}
        tabIndex={tabIndex}
        onFocus={onFocus}
        onKeyDown={onKeyDown}
        onClick={onPick}
        className="absolute inset-0 cursor-pointer rounded-2xl outline-none"
      />
      <div className="pointer-events-none absolute left-3 top-3 flex items-center gap-1.5 [&_[data-slot=badge]]:border-transparent [&_[data-slot=badge]]:bg-card/90 [&_[data-slot=badge]]:text-ink">
        <SkillKindBadge kind={skill.kind} intl={intl} size="sm" />
        {skill.isDefault && (
          <Badge variant="default" size="sm" data-testid="skill-tile-default">
            {intl.formatMessage({ id: "skills.card.default", defaultMessage: "Default" })}
          </Badge>
        )}
      </div>
      <Hint content={toggleHint} tapToOpen={false}>
        <button
          type="button"
          role="checkbox"
          aria-checked={on}
          aria-label={intl.formatMessage({ id: "skills.gallery.add_named", defaultMessage: "Add {name}" }, { name: shown.name })}
          tabIndex={tabIndex}
          onFocus={onFocus}
          onClick={onToggle}
          data-testid="skill-tile-toggle"
          className="group/plus absolute right-1 top-1 flex size-11 cursor-pointer items-center justify-center rounded-full outline-none"
        >
          <span
            aria-hidden
            className={cn(
              "flex size-7 items-center justify-center rounded-full transition-colors group-focus-visible/plus:ring-2 group-focus-visible/plus:ring-ring",
              on ? "bg-spot text-spot-ink" : "bg-card/90 text-ink group-hover/plus:bg-spot group-hover/plus:text-spot-ink",
            )}
          >
            <Mark className="size-4" strokeWidth={2.25} />
          </span>
        </button>
      </Hint>
      <button
        type="button"
        onClick={onEdit}
        tabIndex={tabIndex}
        onFocus={onFocus}
        aria-label={intl.formatMessage({ id: "skills.edit_named", defaultMessage: "Edit skill {name}" }, { name: shown.name })}
        data-testid="skill-tile-edit"
        className={cn(
          "tap-target absolute bottom-2 right-2.5 inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-lg px-2 text-xs font-medium text-dim outline-none transition-opacity",
          "hover:bg-glass-chip hover:text-ink focus-visible:ring-2 focus-visible:ring-ring",
          "opacity-0 group-hover/skill:opacity-100 group-focus-within/skill:opacity-100",
          "[@media(hover:none)]:bottom-0 [@media(hover:none)]:h-11 [@media(hover:none)]:opacity-100",
        )}
      >
        <Pencil className="size-3.5" aria-hidden />
        {intl.formatMessage({ id: "skills.gallery.edit", defaultMessage: "Edit" })}
      </button>
    </div>
  )
}

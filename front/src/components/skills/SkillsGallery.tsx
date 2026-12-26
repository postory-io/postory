"use client"

import { useRef, useState } from "react"
import Link from "next/link"
import { Plus, RotateCw, SearchX, Settings2, SquareSlash, X } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { SegmentGroup } from "@/components/chat/composer/settings"
import { SearchField } from "@/components/chat/composer/settings/SearchField"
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
import { useIsMobile } from "@/hooks/useIsMobile"
import { announceSkillsChanged } from "@/hooks/useSkills"
import { createSkill, updateSkill } from "@/services/skills"
import { MAX_SKILLS_PER_MESSAGE, type CreateSkillRequest, type Skill, type SkillKind } from "@/types/skill"

import { SkillForm } from "./SkillForm"
import { shownSkill } from "./defaultSkillText"
import { SkillGalleryCard } from "./SkillGalleryCard"
import { skillKindLabel } from "./SkillKindIcon"
import type { SkillPanelProps } from "./SkillsControl"
import { SKILLS_SETTINGS_PATH } from "./SkillSlashMenu"
import { appliesItself, searchSkills } from "./skillText"

/** The kinds the filter offers, Video always. */
const KINDS: SkillKind[] = ["general", "image", "video"]
const ALL = "all"

/**
 * The composer's Skills gallery: search, the kinds, and a card per
 * skill with its cover. A click on a card puts its `/slug` in the message being written and
 * closes; its plus toggles it and stays, for several. New and Edit open the skill's form over it, so nobody leaves the chat.
 */
export function SkillsGallery({ open, onOpenChange, ...panel }: SkillPanelProps & { open: boolean; onOpenChange: (open: boolean) => void }) {
  const intl = useIntl()
  const isMobile = useIsMobile()
  const { planFirst } = useAccessState()
  const searchRef = useRef<HTMLInputElement>(null)
  // The skill's form over the gallery: a skill (edit), null (new), undefined (closed).
  const [editing, setEditing] = useState<Skill | null | undefined>(undefined)

  const setEnabled = async (enabled: boolean) => {
    if (!editing) return
    await updateSkill(editing.id, { enabled })
    announceSkillsChanged()
  }

  const save = async (draft: CreateSkillRequest) => {
    if (editing) {
      await updateSkill(editing.id, draft)
      toast.success(intl.formatMessage({ id: "skills.toast.updated", defaultMessage: "Skill saved" }))
    } else {
      await createSkill(draft)
      toast.success(intl.formatMessage({ id: "skills.toast.created", defaultMessage: "Skill created" }))
    }
    announceSkillsChanged()
    setEditing(undefined)
  }

  return (
    // Its submits stay here: a host's form may be an ancestor in React's tree.
    <div className="contents" onSubmit={(event) => event.stopPropagation()}>
      <ResponsiveModal open={open} onOpenChange={onOpenChange} variant="dialog" autoFocus>
        <ResponsiveModalContent
          data-testid="skills-gallery"
          className="h-[92dvh] max-h-[92dvh] sm:max-w-5xl md:h-[min(832px,94vh)] md:max-h-[94vh]"
          classNameWrapperMobile="flex min-h-0 flex-1 flex-col overflow-hidden px-0 pb-0"
          // The search is the first thing to do here; a phone keeps its keyboard down.
          onOpenAutoFocus={(event) => {
            if (isMobile || !searchRef.current) return
            event.preventDefault()
            searchRef.current.focus()
          }}
          // Escape in a search holding words clears it (the field's own handler); the next one closes.
          onEscapeKeyDown={(event) => {
            const target = event.target
            if (target instanceof HTMLInputElement && target.type === "search" && target.value) event.preventDefault()
          }}
        >
          <GalleryBody {...panel} searchRef={searchRef} onEdit={(skill) => { if (skill || !planFirst()) setEditing(skill) }} onDone={() => onOpenChange(false)} />
        </ResponsiveModalContent>
      </ResponsiveModal>
      <SkillForm
        open={editing !== undefined}
        onOpenChange={(next) => { if (!next) setEditing(undefined) }}
        skill={editing ?? null}
        onSubmit={save}
        onSetEnabled={setEnabled}
      />
    </div>
  )
}

interface GalleryBodyProps extends SkillPanelProps {
  searchRef: React.RefObject<HTMLInputElement | null>
  onEdit: (skill: Skill | null) => void
  onDone: () => void
}

const GRID = "grid grid-cols-1 gap-4 min-[560px]:grid-cols-2 min-[960px]:grid-cols-3"

/** What the gallery holds; mounted with it, so each opening starts on every skill. */
function GalleryBody({ skills, isLoading, failed, onRetry, inChat = false, chosenIds, onToggle, searchRef, onEdit, onDone }: GalleryBodyProps) {
  const intl = useIntl()
  const isMobile = useIsMobile()
  const [query, setQuery] = useState("")
  const [kind, setKind] = useState<SkillKind | typeof ALL>(ALL)
  const [focused, setFocused] = useState(0)
  const cards = useRef<Array<HTMLButtonElement | null>>([])
  const grid = useRef<HTMLDivElement>(null)

  // Found by the words its card shows: a default's are in the reader's language.
  const found = new Set(searchSkills(skills.map((skill) => shownSkill(intl, skill)), query).map((skill) => skill.id))
  const shown = skills.filter((skill) => found.has(skill.id) && (kind === ALL || skill.kind === kind))
  const chosen = chosenIds.map((id) => skills.find((skill) => skill.id === id)).filter((skill): skill is Skill => !!skill)
  const count = new Set(chosenIds).size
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

  /** A chosen skill taken off by its chip: the focus goes to the search, the chip being gone. */
  const takeOff = (skill: Skill) => {
    onToggle(skill)
    searchRef.current?.focus()
  }
  const showAll = () => {
    setQuery("")
    setKind(ALL)
    searchRef.current?.focus()
  }

  const newButton = (
    <Button type="button" variant="outline" size="sm" onClick={() => onEdit(null)} data-testid="skills-gallery-new" className="h-9 max-md:h-11">
      <Plus className="size-4" aria-hidden />
      {intl.formatMessage({ id: "skills.create", defaultMessage: "Create skill" })}
    </Button>
  )

  return (
    <>
      <ResponsiveModalHeader className="shrink-0 gap-1 px-4 pb-0 pt-2 text-left md:px-7 md:pr-14 md:pt-6">
        <ResponsiveModalTitle className="font-display text-xl font-title tracking-tight md:text-2xl">
          {intl.formatMessage({ id: "chat.toolbar.skills", defaultMessage: "Skills" })}
        </ResponsiveModalTitle>
        <ResponsiveModalDescription>
          {inChat
            ? intl.formatMessage(
                { id: "skills.gallery.description_chat", defaultMessage: "Auto skills work on their own. Pick up to {max} to use in your message." },
                { max: MAX_SKILLS_PER_MESSAGE },
              )
            : intl.formatMessage(
                { id: "skills.gallery.description", defaultMessage: "Saved instructions Postory follows. Pick up to {max}." },
                { max: MAX_SKILLS_PER_MESSAGE },
              )}
        </ResponsiveModalDescription>
      </ResponsiveModalHeader>

      {skills.length > 0 && (
        <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 px-4 pb-3 pt-4 md:px-7">
          <div className="w-72 max-md:w-full">
            <SegmentGroup
              aria-label={intl.formatMessage({ id: "skills.gallery.kind", defaultMessage: "Kind of skill" })}
              options={[
                { value: ALL, label: intl.formatMessage({ id: "skills.gallery.all", defaultMessage: "All" }) },
                ...KINDS.map((one) => ({ value: one, label: skillKindLabel(one, intl) })),
              ]}
              value={kind}
              onChange={(next) => setKind(next as SkillKind | typeof ALL)}
              data-testid="skills-gallery-kinds"
            />
          </div>
          <SearchField
            ref={searchRef}
            value={query}
            onChange={setQuery}
            label={intl.formatMessage({ id: "chat.toolbar.search_skills", defaultMessage: "Search skills" })}
            className="min-w-0 flex-1 md:ml-auto md:max-w-72"
            data-testid="skill-search"
          />
          {newButton}
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-5 pt-1 md:px-7" data-vaul-no-drag>
        {skills.length === 0 ? (
          isLoading ? <LoadingCards /> : failed ? (
            <EmptyState
              icon={SquareSlash}
              size="compact"
              title={intl.formatMessage({ id: "skills.gallery.failed", defaultMessage: "Couldn’t load your skills" })}
              action={onRetry && (
                <Button type="button" variant="outline" onClick={onRetry} data-testid="skills-gallery-retry">
                  <RotateCw className="size-4" aria-hidden />
                  {intl.formatMessage({ id: "skills.gallery.retry", defaultMessage: "Retry" })}
                </Button>
              )}
              className="mt-4"
              data-testid="skills-gallery-failed"
            />
          ) : (
            <EmptyState
              icon={SquareSlash}
              size="compact"
              title={intl.formatMessage({ id: "skills.gallery.empty", defaultMessage: "No skills yet" })}
              description={intl.formatMessage({ id: "skills.gallery.empty_hint", defaultMessage: "Save instructions once, then add them to any message." })}
              action={newButton}
              className="mt-4"
              data-testid="skills-gallery-empty"
            />
          )
        ) : shown.length === 0 ? (
          <EmptyState
            icon={SearchX}
            size="compact"
            title={query.trim()
              ? intl.formatMessage({ id: "chat.toolbar.no_skills_found", defaultMessage: "No skills match “{query}”" }, { query: query.trim() })
              : intl.formatMessage({ id: "skills.gallery.none_of_kind", defaultMessage: "No skills of this kind yet" })}
            action={(
              <Button type="button" variant="outline" onClick={showAll}>
                {intl.formatMessage({ id: "skills.gallery.show_all", defaultMessage: "Show all skills" })}
              </Button>
            )}
            data-testid="skill-search-empty"
          />
        ) : (
          <div
            ref={grid}
            role="group"
            aria-label={intl.formatMessage({ id: "chat.toolbar.your_skills", defaultMessage: "Your skills" })}
            className={GRID}
            data-testid="skill-options"
          >
            {shown.map((skill, index) => (
              <SkillGalleryCard
                key={skill.id}
                skill={skill}
                auto={appliesItself(skill, inChat)}
                on={chosenIds.includes(skill.id)}
                // One already on stays on; with no room left (said by the host) the gallery stays.
                onPick={() => { if (chosenIds.includes(skill.id) || onToggle(skill)) onDone() }}
                onToggle={() => onToggle(skill)}
                onEdit={() => onEdit(skill)}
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
          <span className="mr-1 whitespace-nowrap text-[13px] tabular-nums text-dim" role="status" data-testid="skills-gallery-count">
            {intl.formatMessage({ id: "skills.gallery.count", defaultMessage: "{count} of {max} picked" }, { count, max: MAX_SKILLS_PER_MESSAGE })}
          </span>
          {!isMobile && chosen.map((skill) => (
            <button
              key={skill.id}
              type="button"
              onClick={() => takeOff(skill)}
              aria-label={intl.formatMessage({ id: "skills.gallery.take_off", defaultMessage: "Take off {name}" }, { name: shownSkill(intl, skill).name })}
              className="tap-target inline-flex h-7 max-w-40 cursor-pointer items-center gap-1 rounded-full bg-spot/15 pl-2.5 pr-1.5 text-xs text-ink outline-none transition-colors hover:bg-spot/30 focus-visible:ring-2 focus-visible:ring-ring"
            >
              <span className="truncate">{shownSkill(intl, skill).name}</span>
              <X className="size-3.5 shrink-0 text-dim" aria-hidden />
            </button>
          ))}
        </div>
        <Link href={SKILLS_SETTINGS_PATH} className="tap-target inline-flex min-h-9 shrink-0 items-center gap-1.5 text-[13px] text-dim hover:text-ink max-md:min-h-11">
          <Settings2 className="size-3.5" aria-hidden />
          {intl.formatMessage({ id: "chat.toolbar.manage_skills", defaultMessage: "Manage skills" })}
        </Link>
        <Button type="button" variant="accent" size="sm" onClick={onDone} data-testid="skills-gallery-done" className="h-9 max-md:h-11">
          {intl.formatMessage({ id: "skills.gallery.done", defaultMessage: "Done" })}
        </Button>
      </div>
    </>
  )
}

function LoadingCards() {
  const intl = useIntl()
  return (
    <div role="status" className={`${GRID} pt-4`}>
      <span className="sr-only">{intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}</span>
      {[0, 1, 2].map((n) => (
        <div key={n} aria-hidden className="overflow-hidden rounded-2xl border border-line2">
          <div className="aspect-[16/9] w-full animate-pulse bg-muted" />
          <div className="flex h-24 flex-col gap-2 p-4">
            <div className="h-4 w-1/2 animate-pulse rounded bg-muted" />
            <div className="h-3 w-full animate-pulse rounded bg-muted" />
          </div>
        </div>
      ))}
    </div>
  )
}

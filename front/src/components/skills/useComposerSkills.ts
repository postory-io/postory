"use client"

import { useCallback, useMemo } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { useSkills } from "@/hooks/useSkills"
import { MAX_SKILLS_PER_MESSAGE, type Skill } from "@/types/skill"

import { addSkillSlug, removeSkillSlug, typedSkills, typedSlugs } from "./skillText"

const NONE_BROUGHT: ReadonlySet<string> = new Set<string>()

/**
 * A composer's skills: the user's list for its `/` menu and panel, and the
 * skills on the message being written — each a `/slug` in its text, drawn in the
 * accent colour (`SkillText`), so taking one off is deleting its text. Off (a composer
 * with no agent run) loads nothing. `broughtSlugs` are the `/slug`s in the message's
 * elements: the server applies those too, so they take room as a typed one does.
 */
export function useComposerSkills(
  enabled: boolean,
  text: { message: string; setMessage: (message: string) => void },
  broughtSlugs: ReadonlySet<string> = NONE_BROUGHT,
) {
  const intl = useIntl()
  const all = useSkills({ enabled })
  // Only the skills that are on: one turned off is in no menu, panel or typed `/slug`.
  const onSkills = useMemo(() => all.skills.filter((s) => s.enabled), [all.skills])
  const { message, setMessage } = text
  const room = MAX_SKILLS_PER_MESSAGE
  // Every `/slug` of the user's in the text, uncapped: past the room the send waits (`refuseOverflow`).
  const typed = useMemo(
    () => (enabled ? typedSkills(message, onSkills, { max: Infinity }) : []),
    [enabled, message, onSkills],
  )
  // The skills the message's elements bring, as the server applies them (no video), not typed already.
  const broughtBy = useCallback((brought: ReadonlySet<string>) => onSkills.filter((s) =>
    brought.has(s.slug) && s.kind !== "video" && !typed.includes(s)), [onSkills, typed])
  const brought = useMemo(() => broughtBy(broughtSlugs), [broughtBy, broughtSlugs])
  const taken = typed.length + brought.length
  /** The slugs the composer colours: every skill of the user's that is on. */
  const slugs = useMemo(() => new Set(onSkills.map((s) => s.slug)), [onSkills])

  const sayMax = useCallback((byItems: boolean) => {
    toast(byItems
      ? intl.formatMessage(
        { id: "elements.skills_max", defaultMessage: "Up to {max} skills per message, counting those your elements add" },
        { max: MAX_SKILLS_PER_MESSAGE },
      )
      : intl.formatMessage({ id: "skills.chip.max", defaultMessage: "Up to {max} skills per message" }, { max: MAX_SKILLS_PER_MESSAGE }))
  }, [intl])

  /** Room for one more: said when there is none. */
  const canAdd = useCallback((skill: Skill) => {
    if (typed.includes(skill) || brought.includes(skill) || taken < room) return true
    sayMax(brought.length > 0)
    return false
  }, [typed, brought, taken, room, sayMax])

  /** Room for what one more element's text brings: said when there is none. */
  const canBring = useCallback((itemText: string) => {
    const more = broughtBy(typedSlugs(itemText)).filter((s) => !brought.includes(s))
    if (more.length === 0 || taken + more.length <= room) return true
    sayMax(true)
    return false
  }, [broughtBy, brought, taken, room, sayMax])

  /** A panel tile: on adds `/slug ` to the text (up to the room left; false: none), off takes it out. */
  const toggle = useCallback((skill: Skill): boolean => {
    if (typed.includes(skill)) setMessage(removeSkillSlug(message, skill.slug))
    else if (canAdd(skill)) setMessage(addSkillSlug(message, skill.slug))
    else return false
    return true
  }, [typed, message, setMessage, canAdd])

  /** More skills typed than a message takes: said, and the send waits. */
  const refuseOverflow = () => {
    if (!enabled || taken <= room) return false
    sayMax(brought.length > 0)
    return true
  }

  /** A send's skills: the `/slug`s typed in its text (which keeps them); `[]` when it holds
   * none, so a chip removed before a new chat's first send applies no more.
   * Nothing until the list is read (loading, or its read failed): a typed `/slug` is not
   * known yet, and a new chat's first turn keeps its creation skills. */
  const take = () => ({ skills: enabled && all.loaded ? typed.slice(0, room) : undefined })

  return {
    enabled, skills: onSkills, isLoading: all.isLoading, failed: all.failed, refresh: all.refresh, typed, slugs, toggle, canAdd, canBring, take,
    refuseOverflow, markUsed: all.markUsed,
  }
}

export type ComposerSkills = ReturnType<typeof useComposerSkills>

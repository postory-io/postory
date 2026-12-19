"use client"

import { useCallback, type RefObject } from "react"
import Link from "next/link"
import { useIntl } from "react-intl"

import type { Skill } from "@/types/skill"

import { shownSkill } from "./defaultSkillText"
import { SkillCover } from "./SkillCover"
import { matchSkills, removeSlashQuery, replaceSlashQuery, slashQueryAt, type SlashQuery } from "./skillText"
import { TextMenu, TextMenuRow } from "./TextMenu"

export const SKILLS_SETTINGS_PATH = "/settings/skills"

export interface SkillSlashMenuProps {
  /** The composer's textarea. Its owner keeps the value: a pick sets it through `onTextChange`. */
  textareaRef: RefObject<HTMLTextAreaElement | null>
  skills: Skill[]
  /** The skills already on this message (shown as chosen, a pick of one does nothing). */
  chosenIds: string[]
  /** A skill picked; `false` refuses it (no room), and the `/query` only leaves the text. */
  onPick: (skill: Skill) => boolean | void
  onTextChange: (value: string) => void
  disabled?: boolean
}

/**
 * The composer's `/` menu (on `TextMenu`): `/` at a line's start or after a
 * space opens the user's skills, filtered by what follows (slug or name), last used first.
 * Picking one puts its `/slug` in the text in place of the `/query`; a refused pick (no room)
 * only takes the query out. With none, it offers to make one.
 */
export function SkillSlashMenu({ textareaRef, skills, chosenIds, onPick, onTextChange, disabled = false }: SkillSlashMenuProps) {
  const intl = useIntl()
  const find = useCallback((query: string) => matchSkills(skills.map((skill) => shownSkill(intl, skill)), query), [skills, intl])
  const pick = useCallback((shown: Skill, value: string, at: SlashQuery) => {
    const skill = skills.find((own) => own.id === shown.id) ?? shown
    const taken = onPick(skill) !== false
    return taken ? replaceSlashQuery(value, at, skill.slug) : removeSlashQuery(value, at)
  }, [onPick, skills])

  return (
    <TextMenu
      textareaRef={textareaRef}
      queryAt={slashQueryAt}
      find={find}
      onPick={pick}
      onTextChange={onTextChange}
      chosenIds={chosenIds}
      disabled={disabled}
      label={intl.formatMessage({ id: "skills.menu.label", defaultMessage: "Your skills" })}
      data-testid="skill-slash-menu"
      renderItem={(skill) => (
        <TextMenuRow
          icon={<SkillCover skill={skill} sizes="64px" className="size-8 shrink-0 rounded-lg" />}
          name={skill.name}
          command={`/${skill.slug}`}
          description={skill.description}
        />
      )}
      empty={
        <div className="px-2.5 py-2 text-sm text-dim">
          {skills.length === 0
            ? intl.formatMessage({ id: "skills.menu.none", defaultMessage: "No skills yet" })
            : intl.formatMessage({ id: "skills.menu.no_match", defaultMessage: "No matching skills" })}
          {" · "}
          <Link href={SKILLS_SETTINGS_PATH} className="font-medium text-spot-text hover:underline">
            {intl.formatMessage({ id: "skills.menu.create", defaultMessage: "Create a skill" })}
          </Link>
        </div>
      }
    />
  )
}

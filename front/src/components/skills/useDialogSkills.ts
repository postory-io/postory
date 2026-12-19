"use client"

import { useCallback, useMemo, useState } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { useSkills } from "@/hooks/useSkills"
import { MAX_SKILLS_PER_MESSAGE, type Skill, type SkillKind } from "@/types/skill"

import type { SkillPanelProps } from "./SkillsControl"

/**
 * The skills a Generate image or Generate video window applies ("image
 * skills in the image modal, skills in the video modal"): the user's skills that are on, of the
 * kinds the server applies there (`general` and `image`, or `general` and `video`), picked in the
 * Skills gallery and sent by id with Generate — at most five, as a chat message's. `onPicked`: called with a skill
 * just turned on (the image window takes the shape it draws in, `Skill.aspect`).
 */
export function useDialogSkills(enabled: boolean, kinds: readonly SkillKind[], onPicked?: (skill: Skill) => void) {
  const intl = useIntl()
  const all = useSkills({ enabled })
  const kindsKey = kinds.join(",")
  const skills = useMemo(
    () => all.skills.filter((s) => s.enabled && kindsKey.split(",").includes(s.kind)),
    [all.skills, kindsKey],
  )
  const [picked, setPicked] = useState<string[]>([])
  // A skill deleted or turned off meanwhile applies no more.
  const chosenIds = useMemo(() => picked.filter((id) => skills.some((s) => s.id === id)), [picked, skills])

  const toggle = useCallback((skill: Skill): boolean => {
    if (chosenIds.includes(skill.id)) {
      setPicked((prev) => prev.filter((id) => id !== skill.id))
      return true
    }
    if (chosenIds.length >= MAX_SKILLS_PER_MESSAGE) {
      toast(intl.formatMessage({ id: "skills.chip.max", defaultMessage: "Up to {max} skills per message" }, { max: MAX_SKILLS_PER_MESSAGE }))
      return false
    }
    setPicked((prev) => [...prev, skill.id])
    onPicked?.(skill)
    return true
  }, [chosenIds, intl, onPicked])

  const panel: SkillPanelProps = {
    skills, isLoading: all.isLoading, failed: all.failed, onRetry: () => void all.refresh(), chosenIds, onToggle: toggle,
  }
  return {
    panel,
    /** The ids a Generate sends; none: no skill. */
    chosenIds,
    /** Start again from these (an Edit or a regenerate keeps what made it). */
    load: setPicked,
    markUsed: all.markUsed,
  }
}

export type DialogSkills = ReturnType<typeof useDialogSkills>

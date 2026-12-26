"use client"

import Link from "next/link"
import { useIntl } from "react-intl"

import { cn } from "@/lib/utils"
import type { SkillUsedRef } from "@/types/skill"

import { SKILLS_SETTINGS_PATH } from "./SkillSlashMenu"
import { SKILL_TEXT } from "./InlineSkillText"

/**
 * Under a reply: the skills it applied, each its `/slug` in the accent colour (
 * text, never badges), "auto" after one the agent picked by its description, so the
 * user sees what shaped it. Each opens Settings → Skills.
 */
export function AppliedSkillsChip({ skills }: { skills: SkillUsedRef[] }) {
  const intl = useIntl()
  if (skills.length === 0) return null
  return (
    // Under the reply's text, led by "Skill" so the line reads.
    <div className="mt-1 flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 text-xs" data-testid="applied-skills">
      <span className="text-faint">
        {intl.formatMessage({ id: "skills.applied.lead", defaultMessage: "{count, plural, one {Skill} other {Skills}}" }, { count: skills.length })}
      </span>
      {skills.map((skill) => (
        <Link
          key={skill.id}
          href={SKILLS_SETTINGS_PATH}
          data-testid="applied-skill-chip"
          aria-label={intl.formatMessage({ id: "skills.applied.label", defaultMessage: "Skill: {name}" }, { name: skill.name })}
          className={cn(SKILL_TEXT, "min-w-0 truncate hover:underline pointer-coarse:-my-3 pointer-coarse:py-3")}
        >
          /{skill.slug}
          {skill.auto && (
            <span className="text-faint">
              {" · "}
              {intl.formatMessage({ id: "skills.applied.auto", defaultMessage: "auto" })}
            </span>
          )}
        </Link>
      ))}
    </div>
  )
}

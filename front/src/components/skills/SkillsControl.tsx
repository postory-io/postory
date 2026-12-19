"use client"

import { useState } from "react"
import { SquareSlash } from "lucide-react"
import { useIntl } from "react-intl"

import { TOOL_ICON, TOOL_PILL } from "@/components/chat/composer/glass"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import type { Skill } from "@/types/skill"

import { SkillsGallery } from "./SkillsGallery"

/** What the Skills gallery shows and does: a skill's `/slug` goes in the message or out of it. */
export interface SkillPanelProps {
  skills: Skill[]
  isLoading: boolean
  chosenIds: string[]
  /** False: no room for one more (the host has said so). */
  onToggle: (skill: Skill) => boolean
  /** The list could not be read: not the same as having none. */
  failed?: boolean
  onRetry?: () => void
  /** The chat's composer: there Postory also picks skills itself, and the gallery says so. */
  inChat?: boolean
}

/** The composer's labelled Skills control: how many are on the message; a click opens the gallery. */
export function SkillsControl({ hint, iconOnly = false, ...props }: SkillPanelProps & { hint?: string; iconOnly?: boolean }) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const count = new Set(props.chosenIds).size
  const name = intl.formatMessage({ id: "chat.toolbar.skills", defaultMessage: "Skills" })
  const label = count > 0 ? intl.formatMessage({ id: "skills.control.label_count", defaultMessage: "Skills: {count} on" }, { count }) : name

  return (
    <>
      <Hint
        content={iconOnly ? label : hint ?? intl.formatMessage({ id: "skills.control.hint", defaultMessage: "Saved instructions to use in this chat" })}
        tapToOpen={false}
      >
        <button
          type="button"
          aria-label={label}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen(true)}
          data-testid="composer-skills"
          className={iconOnly ? TOOL_ICON : cn(TOOL_PILL, "pr-3 max-sm:gap-1 max-sm:px-2")}
        >
          {iconOnly ? (
            // Icon only (the chat composer): its name in the tooltip; a count in a small badge.
            <span className="relative inline-flex">
              <SquareSlash className="size-[18px]" aria-hidden />
              {count > 0 && (
                <span className="absolute -right-2 -top-1.5 inline-flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-seg-on px-0.5 text-[10px] font-semibold tabular-nums leading-none text-ink">
                  {count}
                </span>
              )}
            </span>
          ) : (
            <>
              <SquareSlash className="size-4 shrink-0" aria-hidden />
              <span>{name}</span>
              {count > 0 && (
                <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-seg-on px-1 text-[11px] font-semibold tabular-nums text-ink">
                  {count}
                </span>
              )}
            </>
          )}
        </button>
      </Hint>
      <SkillsGallery open={open} onOpenChange={setOpen} {...props} />
    </>
  )
}

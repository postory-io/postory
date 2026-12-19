"use client"

import { Check, ChevronDown, Languages, ListOrdered, Scissors, Shuffle, SpellCheck, Wand, WrapText } from "lucide-react"
import { PiPenNibStraightLight } from "@/components/ui/reactIconsSubset"
import { useCallback, useEffect, useState } from "react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { safeLocalStorage } from "@/lib/safeStorage"
import { STORAGE_KEYS } from "@/lib/storageKeys"
import { Tooltip, TooltipTrigger, TooltipContent, Hint } from "@/components/ui/tooltip"
import {
  ResponsiveDropdown,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import { CUT_OPTION_LABELS, CUT_OPTIONS } from "@/config/quickActions"
import type { QuickAction } from "@/services/assistant"
import type { LanguageItem } from "@/types/reference"
import { languageDisplayName } from "@/utils/languageName"

type Message = { id: string; defaultMessage: string }

// Quick, one-tap post-assistant actions. `key` is sent as `quick_action`: the server
// states the action and adds the user's format rules (their "Fix & Format"
// skill, else the built-in ones: back/app/services/post_format.py), so every
// surface formats alike. `instruction` is the short ask the edit log keeps.
// `label` stays English (a fallback for other callers); the UI shows `labelMessage`.
export const ASSISTANT_QUICK_ACTIONS: {
  key: QuickAction
  label: string
  labelMessage: Message
  /** Tooltip text for the icon-only chip; falls back to `label`. */
  tooltip?: string
  tooltipMessage?: Message
  icon: React.ComponentType<{ className?: string }>
  instruction: string
}[] = [
  {
    key: "format",
    label: "Format",
    labelMessage: { id: "studio.formatter.quick_format", defaultMessage: "Format" },
    icon: WrapText,
    instruction: "Format this post.",
  },
  {
    key: "grammar",
    label: "Fix grammar",
    labelMessage: { id: "studio.formatter.quick_grammar", defaultMessage: "Fix grammar" },
    tooltip: "Fix",
    tooltipMessage: { id: "composer.assistant.fix_tooltip", defaultMessage: "Fix" },
    icon: SpellCheck,
    instruction: "Fix grammar in this post.",
  },
  {
    key: "fix-format",
    label: "Fix & Format",
    labelMessage: { id: "studio.formatter.quick_fix_format", defaultMessage: "Fix & Format" },
    icon: Wand,
    instruction: "Fix and format this post.",
  },
]

/** A copilot action the composer runs in one tap (3 credits, like every assistant call). */
export type CopilotAction = "improve" | "thread" | "adapt"

export interface CopilotActions {
  onAction: (action: CopilotAction) => void
  /** The part Make a thread splits, named once the post has several; null: the post itself. */
  splitPart: number | null
  /** A channel's own version takes the shared parts' files and waits by place: split there. */
  splitBlocked: boolean
  /** The network Adapt writes for ("Bluesky"); null when no one account is targeted. */
  adaptNetwork: string | null
}

const COPILOT_ICONS = { improve: PiPenNibStraightLight, thread: ListOrdered, adapt: Shuffle } as const

/**
 * The copilot's one-tap chips: Improve, Make a thread, Adapt for this network.
 * Always labelled (an icon alone does not say which network Adapt writes for),
 * in the narrow column and the drawer too. A disabled chip keeps its tooltip
 * (on the wrapper) saying why — Adapt's too (its hint line took
 * a whole row).
 */
function CopilotChips({ copilot, disabled, chipClass }: {
  copilot: CopilotActions
  disabled: boolean
  chipClass: string
}) {
  const { formatMessage } = useIntl()
  const network = copilot.adaptNetwork
  const chips: { action: CopilotAction; label: string; tooltip: string; off: boolean }[] = [
    {
      action: "improve",
      label: formatMessage({ id: "composer.assistant.action_improve", defaultMessage: "Improve" }),
      tooltip: formatMessage({ id: "composer.assistant.action_improve", defaultMessage: "Improve" }),
      off: false,
    },
    {
      action: "thread",
      // Not plain "Make a thread": the editor's add-part button has that name.
      label: formatMessage({ id: "composer.assistant.action_thread_button", defaultMessage: "Make a thread with AI" }),
      tooltip: copilot.splitBlocked
        ? formatMessage({ id: "composer.assistant.action_thread_shared", defaultMessage: "Split it into a thread under All channels" })
        : copilot.splitPart
          ? formatMessage({ id: "composer.assistant.action_thread_part", defaultMessage: "Split part {part} into a thread" }, { part: copilot.splitPart })
          : formatMessage({ id: "composer.assistant.action_thread_button", defaultMessage: "Make a thread with AI" }),
      off: copilot.splitBlocked,
    },
    {
      action: "adapt",
      label: network
        ? formatMessage({ id: "composer.assistant.action_adapt", defaultMessage: "Adapt for {network}" }, { network })
        : formatMessage({ id: "composer.assistant.action_adapt_generic", defaultMessage: "Adapt for this network" }),
      tooltip: network
        ? formatMessage({ id: "composer.assistant.action_adapt", defaultMessage: "Adapt for {network}" }, { network })
        : formatMessage({ id: "composer.assistant.action_adapt_pick", defaultMessage: "Open one channel's version to adapt it for its network" }),
      off: !network,
    },
  ]
  return chips.map(({ action, label, tooltip, off }) => {
    const Icon = COPILOT_ICONS[action]
    return (
      <Tooltip key={action}>
        <TooltipTrigger asChild>
          <span className="inline-flex" data-testid={`copilot-${action}`}>
            <Button
              variant="outline"
              size="sm"
              onClick={() => copilot.onAction(action)}
              disabled={disabled || off}
              aria-label={label}
              className={chipClass}
            >
              <Icon className="size-4 shrink-0" />
              <span className="truncate">{label}</span>
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent>{tooltip}</TooltipContent>
      </Tooltip>
    )
  })
}

/** The fix a Fix split button runs, remembered per browser; grammar until one is picked. */
function useFixAction(): [string, (key: string) => void] {
  const [key, setKey] = useState("grammar")
  useEffect(() => {
    const saved = safeLocalStorage.getItem(STORAGE_KEYS.composerFixAction)
    // Read after mount: a render-time read is a hydration mismatch.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (saved && FIX_ACTIONS.some((qa) => qa.key === saved)) setKey(saved)
  }, [])
  const choose = useCallback((next: string) => {
    setKey(next)
    safeLocalStorage.setItem(STORAGE_KEYS.composerFixAction, next)
  }, [])
  return [key, choose]
}

/**
 * Format / Fix grammar / Fix & format as one split button (
 * the composer footer's split Schedule look): the main part runs the chosen
 * fix and is named by it; the chevron, set off by a line, opens the three.
 * Picking one makes it the button's fix and runs it once — the menu was
 * opened to act.
 */
/** The Fix menu's order (Grammar, Format, Format & grammar). */
const FIX_ACTIONS = ["grammar", "format", "fix-format"].flatMap((key) => ASSISTANT_QUICK_ACTIONS.filter((qa) => qa.key === key))

function FixSplitButton({ disabled, chipClass, onQuickAction }: {
  disabled: boolean
  chipClass: string
  onQuickAction: (instruction: string, label: string, quickAction: QuickAction) => void
}) {
  const { formatMessage } = useIntl()
  const [fixKey, setFixKey] = useFixAction()
  const current = FIX_ACTIONS.find((qa) => qa.key === fixKey) ?? FIX_ACTIONS[0]
  const CurrentIcon = current.icon
  const currentLabel = formatMessage(current.labelMessage)
  const run = (qa: (typeof ASSISTANT_QUICK_ACTIONS)[number]) => onQuickAction(qa.instruction, formatMessage(qa.labelMessage), qa.key)
  return (
    <div className="inline-flex min-w-0" data-testid="assistant-fix-split">
      <Button
        variant="outline"
        size="sm"
        onClick={() => run(current)}
        disabled={disabled}
        data-testid="assistant-fix-run"
        className={cn(chipClass, "rounded-r-none")}
      >
        <CurrentIcon className="size-4 shrink-0" />
        <span className="truncate">{currentLabel}</span>
      </Button>
      <ResponsiveDropdown>
        <ResponsiveDropdownTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            disabled={disabled}
            data-testid="assistant-fix-menu"
            aria-label={formatMessage({ id: "composer.assistant.fix_choose", defaultMessage: "Choose the fix" })}
            className={cn(chipClass, "-ml-px rounded-l-none px-1.5 pointer-coarse:min-w-11")}
          >
            <ChevronDown className="size-3" />
          </Button>
        </ResponsiveDropdownTrigger>
        <ResponsiveDropdownContent
          title={formatMessage({ id: "composer.assistant.fix_menu", defaultMessage: "Fix" })}
          align="start"
          className="w-56"
        >
          {FIX_ACTIONS.map((qa) => {
            const Icon = qa.icon
            return (
              <ResponsiveDropdownItem
                key={qa.key}
                selected={qa.key === current.key}
                onClick={() => {
                  setFixKey(qa.key)
                  run(qa)
                }}
              >
                <span className="flex w-full items-center gap-2">
                  <Icon className="size-4 shrink-0 text-muted-foreground" />
                  {formatMessage(qa.labelMessage)}
                  {qa.key === current.key && <Check className="ml-auto size-4 shrink-0" aria-hidden="true" />}
                </span>
              </ResponsiveDropdownItem>
            )
          })}
        </ResponsiveDropdownContent>
      </ResponsiveDropdown>
    </div>
  )
}

/**
 * The one-tap edit strip: the copilot chips (when the host has them), Format /
 * Fix grammar / Fix & format (one Fix split button beside the copilot), plus the two
 * parameterised actions. Every button
 * fires immediately.
 *
 * Standalone so a host can hand it to `ChatInput` as its bottom bar — the
 * same slot the chat's own config row sits in.
 */
export function PostAssistantActions({
  busy,
  quickActionsDisabled,
  languages,
  onQuickAction,
  onCut,
  onTranslate,
  showLabels = false,
  copilot,
}: {
  busy: boolean
  /** Nothing to act on (empty post) — the buttons would just burn quota. */
  quickActionsDisabled: boolean
  languages: LanguageItem[]
  onQuickAction: (instruction: string, label: string, quickAction: QuickAction) => void
  onCut: (limit: number) => void
  onTranslate: (lang: { slug: string; name: string }) => void
  showLabels?: boolean
  copilot?: CopilotActions
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  const cutLabel = formatMessage({ id: "studio.formatter.cut", defaultMessage: "Cut" })
  const cutTitle = formatMessage({ id: "studio.formatter.cut_title", defaultMessage: "Cut to length" })
  const translateLabel = formatMessage({ id: "studio.formatter.translate", defaultMessage: "Translate" })
  // The composer's column (with the copilot): a compact labelled chip each —
  // Improve, Thread, Adapt, the Fix split button, then the
  // Cut and Translate menus.
  const compact = !!copilot && !showLabels
  const labeled = showLabels || compact
  // 44px on touch, as the composer's other chips (ScheduleRowChip).
  const chipClass = compact ? "h-7 min-w-0 gap-1.5 px-2 text-xs pointer-coarse:h-11" : "gap-2 min-w-0"
  return (
  <div className={cn("flex shrink-0 flex-wrap", compact ? "gap-1.5" : "gap-2")}>
    {copilot && <CopilotChips copilot={copilot} disabled={busy || quickActionsDisabled} chipClass={chipClass} />}
    {compact ? (
      <FixSplitButton
        disabled={busy || quickActionsDisabled}
        chipClass={chipClass}
        onQuickAction={onQuickAction}
      />
    ) : ASSISTANT_QUICK_ACTIONS.map((qa) => {
      const Icon = qa.icon
      const label = formatMessage(qa.labelMessage)
      const tooltip = qa.tooltipMessage ? formatMessage(qa.tooltipMessage) : label
      if (labeled) {
        return (
          <Button
            key={qa.key}
            variant="outline"
            size="sm"
            onClick={() => onQuickAction(qa.instruction, label, qa.key)}
            disabled={busy || quickActionsDisabled}
            className={chipClass}
          >
            <Icon className="size-4 shrink-0" />
            <span className="truncate">{label}</span>
          </Button>
        )
      }
      return (
        <Tooltip key={qa.key}>
          <TooltipTrigger asChild>
            <Button
              variant="outline"
              size="icon-sm"
              onClick={() => onQuickAction(qa.instruction, label, qa.key)}
              disabled={busy || quickActionsDisabled}
              aria-label={tooltip}
            >
              <Icon className="size-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{tooltip}</TooltipContent>
        </Tooltip>
      )
    })}

    {/* Cut — pick a char limit; shortens the post (with verify/retry). */}
    <ResponsiveDropdown>
      {/* A dropdown trigger takes no tooltip props: the hint sits on a span around it. */}
      <Hint content={compact ? null : cutTitle} tapToOpen={false}>
        <span className="inline-flex min-w-0">
          <ResponsiveDropdownTrigger asChild>
            <Button
              variant="outline"
              size={labeled ? "sm" : "icon-sm"}
              disabled={busy || quickActionsDisabled}
              aria-label={compact ? cutTitle : cutLabel}
              className={labeled ? chipClass : "gap-2 min-w-0"}
            >
              <Scissors className="size-4 shrink-0" />
              {labeled && (
                <>
                  <span className="truncate">{compact ? cutTitle : cutLabel}</span>
                  <ChevronDown className="size-3" />
                </>
              )}
            </Button>
          </ResponsiveDropdownTrigger>
        </span>
      </Hint>
      <ResponsiveDropdownContent
        title={cutTitle}
        align="start"
        className="w-56 max-h-64 overflow-y-auto"
      >
        {CUT_OPTIONS.map((opt) => (
          <ResponsiveDropdownItem
            key={opt.value}
            onClick={() => onCut(Number(opt.value))}
          >
            {CUT_OPTION_LABELS[opt.value] ? formatMessage(CUT_OPTION_LABELS[opt.value]) : opt.label}
          </ResponsiveDropdownItem>
        ))}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>

    {/* Translate — pick a language; translates the whole post immediately. */}
    {languages.length > 0 && (
      <ResponsiveDropdown>
        <Hint content={labeled ? null : translateLabel} tapToOpen={false}>
          <span className="inline-flex min-w-0">
            <ResponsiveDropdownTrigger asChild>
              <Button
                variant="outline"
                size={labeled ? "sm" : "icon-sm"}
                disabled={busy || quickActionsDisabled}
                aria-label={translateLabel}
                className={labeled ? chipClass : "gap-2 min-w-0"}
              >
                <Languages className="size-4 shrink-0" />
                {labeled && (
                  <>
                    <span className="truncate">{translateLabel}</span>
                    <ChevronDown className="size-3" />
                  </>
                )}
              </Button>
            </ResponsiveDropdownTrigger>
          </span>
        </Hint>
        <ResponsiveDropdownContent
          title={translateLabel}
          align="start"
          className="w-56 max-h-64 overflow-y-auto"
        >
          {languages.map((lang) => (
            <ResponsiveDropdownItem
              key={lang.id}
              onClick={() => onTranslate({ slug: lang.slug, name: lang.name })}
            >
              {languageDisplayName(intl, lang.slug, lang.name)}
            </ResponsiveDropdownItem>
          ))}
        </ResponsiveDropdownContent>
      </ResponsiveDropdown>
    )}
  </div>
  )
}

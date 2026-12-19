"use client"

import { createElement, type ReactNode } from "react"
import { Copy, LogIn } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { copyText } from "@/lib/copyText"
import { CommandCopy, CommandWords, START_COMMAND } from "@/components/localAi/CommandCopy"
import { ResponsiveDropdownItem } from "@/components/ui/responsive-dropdown"
import { isSectionModelPickable, startCommandShownBefore, type ModelMenuSection } from "@/hooks/useModelMenu"
import { openSubscriptionLogin } from "@/lib/subscriptionLogin"
import { cn } from "@/lib/utils"
import { getAiModelIcon } from "@/utils/referenceIcons"

/**
 * The look of a model menu's local subscription sections (one per provider: Claude, Codex, …): a heading, the
 * section's models (one per writer, named without the heading's word) and, only while it is not ready, what is wrong and
 * what to do: "Connect account" opens the sign-in dialog while no account is connected, and the command that starts the
 * local AI service is the user's to copy. A connected account is changed or logged out in Settings alone.
 * Shown only while sections exist (a local install with the mode on); the menus render exactly as before
 * otherwise.
 */

interface SectionStatus {
  /** What is wrong, in a few words. */
  line: string
  /** The command that starts the local AI service, while it is what is missing. */
  command: string | null
}

/** A not-ready section's line and command, from its state; null while it is ready. */
export function useSectionStatus(section: Pick<ModelMenuSection, "state" | "resetsAt" | "transport">, repeated = false): SectionStatus | null {
  const intl = useIntl()
  // An Ollama server: its address and key are set in Settings; there is no account to connect or service to start.
  if (section.transport === "ollama" && section.state !== "ready") {
    return {
      line: section.state === "logged_out"
        ? intl.formatMessage({ id: "model_sections.ollama_key_refused", defaultMessage: "Your Ollama server refused the API key. Check it in Settings." })
        : intl.formatMessage({ id: "model_sections.ollama_unavailable", defaultMessage: "Your Ollama server isn't answering. Start it or check its address in Settings." }),
      command: null,
    }
  }
  switch (section.state) {
    case "ready":
      return null
    case "logged_out":
      return {
        line: intl.formatMessage({ id: "model_sections.logged_out", defaultMessage: "Not logged in." }),
        command: null,
      }
    case "limited":
      return {
        line: section.resetsAt
          ? intl.formatMessage(
              { id: "model_sections.limited_until", defaultMessage: "Usage limit reached. Resets {when}." },
              { when: intl.formatDate(section.resetsAt, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) },
            )
          : intl.formatMessage({ id: "model_sections.limited", defaultMessage: "Usage limit reached. Try again later." }),
        command: null,
      }
    default:
      if (repeated) return { line: intl.formatMessage({ id: "model_sections.unavailable_again", defaultMessage: "Local AI isn't running." }), command: null }
      return {
        line: intl.formatMessage({ id: "model_sections.unavailable", defaultMessage: "Local AI isn't running. Run in the project folder:" }),
        command: START_COMMAND,
      }
  }
}

/** The sign-in a menu offers: only while no account is connected. */
function useConnectAction(state: ModelMenuSection["state"], transport: ModelMenuSection["transport"] = "bridge"): string | null {
  const { formatMessage } = useIntl()
  return state === "logged_out" && transport === "bridge" ? formatMessage({ id: "model_sections.connect_account", defaultMessage: "Connect account" }) : null
}

/** A not-ready section's note under its models in a panel: the line, the command to copy and "Connect account". */
export function SectionStatusNote({ section, repeated }: { section: ModelMenuSection; repeated?: boolean }) {
  const status = useSectionStatus(section, repeated)
  const action = useConnectAction(section.state, section.transport)
  if (!status) return null
  return (
    <div className="flex flex-col items-start gap-1.5 px-2 pt-0.5" data-testid={`model-section-status-${section.key}`}>
      <p className="text-[12.5px] leading-[17px] text-wait-text">{status.line}</p>
      {status.command && <div className="self-stretch"><CommandCopy command={status.command} /></div>}
      {action && (
        <button
          type="button"
          onClick={() => openSubscriptionLogin(section.key)}
          aria-label={`${action}: ${section.title}`}
          className="flex items-center gap-1.5 rounded-md bg-glass-chip px-2.5 py-1.5 text-[12.5px] font-medium leading-[17px] text-ink outline-none transition-colors hover:bg-glass-hover focus-visible:ring-2 focus-visible:ring-ring"
        >
          <LogIn className="size-3.5" aria-hidden />
          {action}
        </button>
      )}
    </div>
  )
}

/**
 * The sections in a ResponsiveDropdown (the chat and post-drawer model menu, Recreate
 * with…): a heading, the model as an item (off while not ready) and, while not ready, the
 * line, the command and a "Copy command" item — an item, so arrows reach it.
 */
interface MenuSectionsProps {
  sections: ModelMenuSection[]
  selectedSlug?: string | null
  onPick: (model: { slug: string; name: string }) => void
  /** `spaced`: the menu's items set their mark in a gap-2 row (Recreate with…); else the mark carries mr-2 (the model menu). */
  itemLayout?: "mark" | "spaced"
}

/**
 * A dropdown model menu's API models (its children) and, while there are sections, the sections in a column to their
 * right, so both show at once; the phone's sheet keeps them under the models. With no
 * sections it renders the children alone, as the menus always did.
 */
export function MenuModelSections({ sections, ...rest }: MenuSectionsProps) {
  return (
    <>
      {sections.map((section, index) => (
        <MenuSection key={section.key} section={section} repeated={startCommandShownBefore(sections, index)} {...rest} />
      ))}
    </>
  )
}

/** Its menu's own trigger (the first open menu button: a submenu's sits after it, in the portal). */
function openMenuTrigger(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[aria-haspopup="menu"][aria-expanded="true"]')
}

/** Once the menu has closed and its content left (its exit animation), focus the trigger if nothing holds the focus. */
function handFocusAfterClose(trigger: HTMLElement) {
  const started = performance.now()
  const tick = () => {
    if (!trigger.isConnected || performance.now() - started > 1000) return
    const active = document.activeElement
    const closed = trigger.getAttribute("aria-expanded") !== "true"
    if (closed && (!active || active === document.body)) {
      trigger.focus()
      return
    }
    // Still open, or the focus still in the leaving menu: look again; elsewhere, something else took it.
    if (!closed || active?.closest('[role="menu"]')) requestAnimationFrame(tick)
  }
  requestAnimationFrame(tick)
}

function MenuSection({ section, repeated, selectedSlug, onPick, itemLayout = "mark" }: Omit<MenuSectionsProps, "sections"> & { section: ModelMenuSection; repeated: boolean }) {
  const { formatMessage } = useIntl()
  const status = useSectionStatus(section, repeated)
  const action = useConnectAction(section.state, section.transport)
  return (
    <div role="group" aria-label={section.title} data-testid={`model-section-${section.key}`} className="mt-1 border-t border-border pt-1">
      <div className="px-3 pb-0.5 pt-1.5 text-xs text-muted-foreground">{section.title}</div>
      {section.models.map((model) => (
        <ResponsiveDropdownItem
          key={model.slug}
          disabled={!isSectionModelPickable(section, model)}
          selected={selectedSlug === model.slug}
          onClick={() => onPick({ slug: model.slug, name: model.name })}
        >
          <ItemLabel
            icon={createElement(getAiModelIcon(model.slug), { className: cn("size-4 shrink-0", itemLayout === "mark" && "mr-2") })}
            spaced={itemLayout === "spaced"}
          >
            {model.menuName ?? model.name}
          </ItemLabel>
        </ResponsiveDropdownItem>
      ))}
      {status && (
        <div className="flex max-w-72 flex-col gap-1 px-3 pb-1 pt-0.5">
          <p className="text-xs leading-4 text-wait-text">{status.line}</p>
          {status.command && (
            <code className="select-all break-words rounded-md bg-muted px-2 py-1.5 font-mono text-xs leading-4 text-foreground"><CommandWords command={status.command} /></code>
          )}
        </div>
      )}
      {action && (
        <ResponsiveDropdownItem onClick={() => openSubscriptionLogin(section.key)}>
          <ItemLabel icon={<LogIn className={cn("size-4 shrink-0", itemLayout === "mark" && "mr-2")} />} spaced={itemLayout === "spaced"}>
            {action}
          </ItemLabel>
        </ResponsiveDropdownItem>
      )}
      {status?.command && (
        <ResponsiveDropdownItem
          onClick={() => {
            const command = status.command!
            // A menu that keeps no focus on close (Recreate with…) would drop it on the page: hand it to the trigger.
            const trigger = openMenuTrigger()
            if (trigger) handFocusAfterClose(trigger)
            copyText(command).then(
              () => toast.success(formatMessage({ id: "model_sections.copied", defaultMessage: "Command copied" })),
              () => toast.error(formatMessage({ id: "model_sections.copy_failed", defaultMessage: "Couldn't copy. Select the command and copy it." })),
            )
          }}
        >
          <ItemLabel icon={<Copy className={cn("size-4 shrink-0", itemLayout === "mark" && "mr-2")} />} spaced={itemLayout === "spaced"}>
            {formatMessage({ id: "model_sections.copy_command", defaultMessage: "Copy command" })}
          </ItemLabel>
        </ResponsiveDropdownItem>
      )}
    </div>
  )
}

function ItemLabel({ icon, spaced, children }: { icon: ReactNode; spaced: boolean; children: ReactNode }) {
  if (!spaced) return <>{icon}{children}</>
  return <span className="flex items-center gap-2">{icon}{children}</span>
}

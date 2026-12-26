"use client"

import * as React from "react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import type { AllReferences, DropdownOption } from "@/types/reference"
import type { Element } from "@/types/elements"
import { ComposerContextPanel, type ToolConnectorsPanelProps } from "@/components/chat/composer/ComposerContextPanel"
import { ElementsControl } from "@/components/elements/ElementsControl"
import type { ElementPanelProps } from "@/components/elements/ElementsGallery"
import { SkillsControl, type SkillPanelProps } from "@/components/skills/SkillsControl"
import { ModelDropdown } from "./dropdowns"
import { ToolScroller } from "./composer/ToolScroller"
import { SendStopButton } from "./SendStopButton"
import { SkillTextarea } from "@/components/skills/InlineSkillText"
import { ownTextLength } from "@/components/skills/skillText"
import { useChatTextareaAutosize } from "./useChatTextareaAutosize"
import { CHAT_MESSAGE_NEAR_LIMIT, MAX_CHAT_MESSAGE_CHARS, isChatMessageTooLong } from "./chatMessageLimit"

/**
 * The composer's character count, at the text's top right above its first line: the bare number,
 * the skills' and Elements' `/slug`s and `@slug`s left out. Near the server's
 * limit it is "count / limit" of the whole message, as the server counts it, red past it; a host
 * with no such limit (the Formatter) keeps the number.
 */
function MessageCount({ message, limited, skillSlugs, elementSlugs }: {
  message: string
  limited: boolean
  skillSlugs?: ReadonlySet<string>
  elementSlugs?: ReadonlySet<string>
}) {
  const intl = useIntl()
  const near = limited && message.length >= CHAT_MESSAGE_NEAR_LIMIT
  const count = near ? message.length : ownTextLength(message, skillSlugs, elementSlugs)
  if (count === 0) return null
  const over = limited && isChatMessageTooLong(message)
  return (
    <span
      data-testid="chat-composer-count"
      className={cn(
        "pointer-events-none absolute top-1 right-4 text-[11px] leading-3 tabular-nums text-faint",
        over && "font-medium text-block-text",
      )}
    >
      {near
        ? <span className="ltr-run">{`${intl.formatNumber(count)} / ${intl.formatNumber(MAX_CHAT_MESSAGE_CHARS)}`}</span>
        : count}
    </span>
  )
}

/** The text with the attach tile at its left; attached tiles take the row over it. A touch field scrolls early, so its text starts under the count. */
const TEXT_AREA = "relative flex flex-wrap items-start gap-x-3 gap-y-3 px-3 pt-3 pb-3 pointer-coarse:pt-4 sm:gap-x-4"

/** The tools' row: settings stay together on the left and scroll when needed; Send stays in view. */
const ROW = "flex min-w-0 items-center gap-2 px-3 pb-3 max-sm:gap-1.5"
const ROW_END = "flex shrink-0 items-center gap-1 sm:gap-1.5"

/**
 * The text itself. Empty on a phone it is as tall as its hint, which a longer language wraps
 * past the two or three rows an English one takes.
 */
const FIELD =
  "w-full resize-none bg-transparent text-foreground placeholder:text-muted-foreground max-md:placeholder:text-[14px] outline-none text-base leading-6 md:text-base md:leading-6 notranslate " +
  "max-md:placeholder-shown:field-sizing-content max-md:placeholder-shown:h-auto! max-md:placeholder-shown:min-h-12"

/** Why Send is held, under the text. */
function TooLongNotice({ text }: { text?: string | null }) {
  if (!text) return null
  return <p role="alert" className="px-4 pb-1 text-xs text-block-text">{text}</p>
}

// Simple input variant (used in chat page)
interface SimpleInputProps {
  /** The host's ref on the textarea (its `/` menu reads it); omitted, its own. */
  textareaRef?: React.RefObject<HTMLTextAreaElement | null>
  /** The Skills control with the other settings. */
  skillPanel?: SkillPanelProps
  /** The user's skill slugs: a `/slug` typed in the text shows in the accent colour. */
  skillSlugs?: ReadonlySet<string>
  /** The Elements control beside Skills, and its items' slugs: a `@slug` in the text shows in the accent colour. */
  elementPanel?: ElementPanelProps
  elementSlugs?: ReadonlySet<string>
  elementItems?: readonly Element[]
  /** The user's connector slugs: their `@slug`s show in the accent colour. */
  connectorSlugs?: ReadonlySet<string>
  /** The Connectors popover: which of the user's connectors this chat's agent may use. */
  toolConnectorPanel?: ToolConnectorsPanelProps
  message: string
  onMessageChange: (message: string) => void
  onKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void
  onSubmit: () => void
  placeholder: string
  isLoading: boolean
  onStop?: () => void
  /** Stop was pressed and the turn is still closing: "Stopping…". */
  isStopping?: boolean
  /** The account stack, format and model pills (Studio); a host without an agent run has none. */
  formatRow?: React.ReactNode
  /** The attach tile at the text's top left, with the attached tiles after it (a composer with photos). */
  attach?: React.ReactNode
  /** Something is attached: the tiles take their own row, over the text. */
  attached?: boolean
  /** The image pill, after the format row. */
  imageControls?: React.ReactNode
  /** Send waits: a photo still uploads, or the host holds it (`sendTitle` says why). */
  sendBlocked?: boolean
  /** The send button's hint while the host holds the send (the start page at 0 credits). */
  sendTitle?: string
  /** The chat message limit applies (an agent turn; the Formatter's instruction has its own). */
  limited?: boolean
  /** The message is over the length limit: why Send is held, shown under the text. */
  tooLongNotice?: string | null
}

export function SimpleInput({
  textareaRef: hostRef,
  skillPanel,
  skillSlugs,
  elementPanel,
  elementSlugs,
  elementItems,
  connectorSlugs,
  toolConnectorPanel,
  message,
  onMessageChange,
  onKeyDown,
  onSubmit,
  placeholder,
  isLoading,
  onStop,
  isStopping,
  formatRow,
  attach,
  attached = false,
  imageControls,
  sendBlocked = false,
  sendTitle,
  limited = false,
  tooLongNotice,
}: SimpleInputProps) {
  const ownRef = React.useRef<HTMLTextAreaElement>(null)
  const textareaRef = hostRef ?? ownRef

  useChatTextareaAutosize(textareaRef, message)

  return (
    <>
      <div className={TEXT_AREA}>
        <MessageCount message={message} limited={limited} skillSlugs={skillSlugs} elementSlugs={elementSlugs} />
        {attach}
        <div className={cn("min-w-0 flex-1", attached && "basis-full")}>
          <SkillTextarea
            textareaRef={textareaRef}
            slugs={skillSlugs}
            elementSlugs={elementSlugs}
            elementItems={elementItems}
            connectorSlugs={connectorSlugs}
            data-testid="chat-composer"
            translate="no"
            value={message}
            onChange={(e) => onMessageChange(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={placeholder}
            rows={2}
            className={FIELD}
          />
        </div>
      </div>
      <TooLongNotice text={tooLongNotice} />
      <div className={ROW}>
        <ToolScroller>
          {formatRow}
          {imageControls}
          {skillPanel && <SkillsControl {...skillPanel} iconOnly />}
          {elementPanel && <ElementsControl {...elementPanel} iconOnly />}
          {toolConnectorPanel && <ComposerContextPanel toolConnectors={toolConnectorPanel} />}
        </ToolScroller>
        <div className={ROW_END}>
          <SendStopButton
            isLoading={isLoading}
            isStopping={isStopping}
            title={sendTitle}
            onClick={isLoading ? onStop : onSubmit}
            disabled={isLoading ? !onStop : sendBlocked}
          />
        </div>
      </div>
    </>
  )
}

// Full input variant (used in home pages)
interface FullInputProps {
  textareaRef: React.RefObject<HTMLTextAreaElement | null>
  message: string
  onMessageChange: (message: string) => void
  onKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void
  onSubmit: () => void
  placeholder: string
  rows: number
  canSubmit: boolean
  isLoading: boolean
  onStop?: () => void
  /** Stop was pressed and the turn is still closing: "Stopping…". */
  isStopping?: boolean
  referenceData: AllReferences
  selectedModel: DropdownOption | null
  onSelectModel: (model: DropdownOption | null) => void
  /** The Skills control, before the elements. */
  skillPanel?: SkillPanelProps
  /** The user's skill slugs: a `/slug` typed in the text shows in the accent colour. */
  skillSlugs?: ReadonlySet<string>
  /** The Elements control beside Skills, and its items' slugs: a `@slug` in the text shows in the accent colour. */
  elementPanel?: ElementPanelProps
  elementSlugs?: ReadonlySet<string>
  elementItems?: readonly Element[]
  /** The user's connector slugs: their `@slug`s show in the accent colour. */
  connectorSlugs?: ReadonlySet<string>
  /** The Connectors popover: which of the user's connectors this chat's agent may use. */
  toolConnectorPanel?: ToolConnectorsPanelProps
  hideModelDropdown?: boolean
  /** The account stack, format and model pills, at the row's start (Studio). */
  formatRow?: React.ReactNode
  /** The attach tile at the text's top left, with the attached tiles after it (a composer with photos). */
  attach?: React.ReactNode
  /** Something is attached: the tiles take their own row, over the text. */
  attached?: boolean
  /** The image pill, after the format row. */
  imageControls?: React.ReactNode
  /** The send button's hint while the host holds the send (the start page at 0 credits). */
  sendTitle?: string
  /** Send in words, not the arrow alone (the Create window's "Continue in chat"). */
  sendLabel?: string
  /** The chat message limit applies (an agent turn; the Formatter's instruction has its own). */
  limited?: boolean
  /** The message is over the length limit: why Send is held, shown under the text. */
  tooLongNotice?: string | null
}

export function FullInput({
  textareaRef,
  message,
  onMessageChange,
  onKeyDown,
  onSubmit,
  placeholder,
  rows,
  canSubmit,
  isLoading,
  onStop,
  isStopping,
  referenceData,
  selectedModel,
  onSelectModel,
  skillPanel,
  skillSlugs,
  elementPanel,
  elementSlugs,
  elementItems,
  connectorSlugs,
  toolConnectorPanel,
  hideModelDropdown,
  formatRow,
  attach,
  attached = false,
  imageControls,
  sendTitle,
  sendLabel,
  limited = false,
  tooLongNotice,
}: FullInputProps) {
  // Here, where the field mounts: a draft kept from the last visit is in it from the first render.
  useChatTextareaAutosize(textareaRef, message)

  return (
    <>
      <div className={TEXT_AREA}>
        <MessageCount message={message} limited={limited} skillSlugs={skillSlugs} elementSlugs={elementSlugs} />
        {attach}
        <div className={cn("min-w-0 flex-1", attached && "basis-full", attach && !attached && "sm:pt-2")}>
          <SkillTextarea
            textareaRef={textareaRef}
            slugs={skillSlugs}
            elementSlugs={elementSlugs}
            elementItems={elementItems}
            connectorSlugs={connectorSlugs}
            data-testid="chat-composer"
            translate="no"
            value={message}
            onChange={(e) => onMessageChange(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={placeholder}
            rows={rows}
            className={FIELD}
          />
        </div>
      </div>
      <TooLongNotice text={tooLongNotice} />

      {/* accounts · format · model · image · skills · elements … | Send */}
      <div className={ROW}>
        <ToolScroller>
          {formatRow}
          {imageControls}
          {skillPanel && <SkillsControl {...skillPanel} iconOnly />}
          {elementPanel && <ElementsControl {...elementPanel} iconOnly />}
          {toolConnectorPanel && <ComposerContextPanel toolConnectors={toolConnectorPanel} />}
          {!hideModelDropdown && (
            <ModelDropdown
              models={referenceData.aiModels}
              selectedModel={selectedModel}
              onSelectModel={(m) => onSelectModel(m)}
              variant="ghost"
            />
          )}
        </ToolScroller>
        <div className={ROW_END}>
          <SendStopButton
            isLoading={isLoading}
            isStopping={isStopping}
            title={sendTitle}
            label={sendLabel}
            onClick={isLoading ? onStop : onSubmit}
            disabled={isLoading ? !onStop : !canSubmit}
          />
        </div>
      </div>
    </>
  )
}

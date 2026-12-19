"use client"

import { useCallback, useMemo, type RefObject } from "react"
import { AudioLines, Film } from "lucide-react"
import { useIntl } from "react-intl"

import type { ChatFileKind } from "@/components/chat/attachments/chatPhotoLabel"

import type { ToolConnectorsPanelProps } from "@/components/chat/composer/ComposerContextPanel"
import { ElementThumb } from "@/components/elements/ElementThumb"
import { matchElements } from "@/components/elements/elementTokens"
import { slashQueryAt } from "@/components/skills/skillText"
import { TextMenu, TextMenuRow } from "@/components/skills/TextMenu"
import { replaceQuery, type TextQuery } from "@/components/skills/textMenuQuery"
import { useToolConnections } from "@/hooks/useToolConnections"
import type { Element } from "@/types/elements"

import {
  addConnectorSlug,
  connectorChoices,
  connectorQueryAt,
  matchConnectors,
  removeConnectorSlug,
  typedConnectors,
  type ConnectorChoice,
} from "./connectorTokens"
import { ToolConnectorLogo } from "./ToolConnectorLogo"

/**
 * The composer's connectors, as `useComposerElements` holds its elements: the
 * user's connections with their `@slug`s — every one, for the text's colour; the ready ones (on in
 * Settings and connected), for the `@` menu and the Connectors tab. What the message names by
 * `@slug` is the tab's choice: a row puts the token in the text or takes it out, nothing else is
 * kept. Off (a chat whose agent takes no connectors) loads nothing.
 */
export function useComposerConnectors(
  available: boolean,
  { message, setMessage }: { message: string; setMessage: (message: string) => void },
) {
  const { connections, isLoading, failed, refresh } = useToolConnections({ enabled: available })
  const choices = useMemo(() => (available ? connectorChoices(connections) : []), [available, connections])
  const ready = useMemo(
    () => choices.filter(({ connection }) => connection.enabled && connection.status === "connected"),
    [choices],
  )
  const slugs = useMemo(() => new Set(choices.map((one) => one.slug)), [choices])
  const chosenIds = useMemo(() => typedConnectors(message, ready).map((one) => one.id), [message, ready])
  const onToggle = useCallback((id: string) => {
    const choice = ready.find((one) => one.id === id)
    if (!choice) return
    setMessage(chosenIds.includes(id) ? removeConnectorSlug(message, choice.slug) : addConnectorSlug(message, choice.slug))
  }, [ready, chosenIds, message, setMessage])
  const panel = useMemo<ToolConnectorsPanelProps>(() => ({
    available,
    connections: ready.map((one) => one.connection),
    isLoading,
    failed,
    onRetry: () => void refresh(),
    needsSettings: choices.length > ready.length,
    chosenIds,
    onToggle,
  }), [available, ready, isLoading, failed, refresh, choices.length, chosenIds, onToggle])
  return { ready, slugs, panel }
}

/** Inside a `/query` the `/` menu is open: never two at once. */
const queryAt = (value: string, caret: number) => (slashQueryAt(value, caret) ? null : connectorQueryAt(value, caret))

/** A file the `@` menu offers: its chat number and kind, the name the words use for it ("Photo 5"). */
export interface MentionFile {
  key: string
  n: number
  kind: ChatFileKind
  name: string
  /** Its picture (a photo's, a video's poster or file), none for audio. */
  url: string | null
  /** Sent with this message (its tile in the strip), not one the chat already holds. */
  inMessage: boolean
}

type MenuItem =
  | { id: string; type: "element"; item: Element }
  | { id: string; type: "file"; file: MentionFile }
  | { id: string; type: "connector"; choice: ConnectorChoice }

/** A file a query finds: its kind or name starting with it ("p", "photo", "photo5", "aud"), any spaces aside. */
function fileMatches(file: MentionFile, query: string): boolean {
  const q = query.toLowerCase().replace(/\s+/g, "")
  if (!q) return true
  return file.name.toLowerCase().replace(/\s+/g, "").startsWith(q) || file.kind.startsWith(q)
}

interface ConnectorMenuProps {
  textareaRef: RefObject<HTMLTextAreaElement | null>
  /** The connectors it offers: those the agent can use now (one needing Settings is not offered). */
  choices: ConnectorChoice[]
  /** The connectors' tab; none: the chat takes no connectors, the menu lists files alone. */
  panel?: ToolConnectorsPanelProps
  /** The user's elements it offers first: last used first. */
  elements?: Element[]
  /** The elements already in the text (shown as chosen). */
  chosenElementIds?: string[]
  /** An element picked; `false` refuses it (no room for its skills), and the `@query` only leaves the text. */
  onPickElement?: (item: Element) => boolean
  /** The files it offers next: this message's, then the chat's own (newest first). */
  files?: MentionFile[]
  onTextChange: (value: string) => void
  disabled?: boolean
}

/** How many of the chat's earlier files the menu lists (this message's are always all there). */
const EARLIER_FILES = 8

/**
 * The composer's `@` menu (on `TextMenu`, as `/`): `@` lists the user's elements (cover,
 * last used first), then the files this message and the chat hold (by name, as
 * `@Image 1`), then the user's ready connectors; the letters after it search all three. An element
 * puts `@slug` (its text and files join the message), a file its name ("Photo 5 ", no `@`: the agent
 * reads the words, nothing else parses it), a connector `@slug`.
 */
export function ConnectorMenu({
  textareaRef, choices, panel, elements = [], chosenElementIds = [], onPickElement, files = [], onTextChange,
  disabled = false,
}: ConnectorMenuProps) {
  const intl = useIntl()
  const connectorsOn = !!panel?.available
  const elementsLabel = intl.formatMessage({ id: "chat.mention.elements", defaultMessage: "Elements" })
  const attached = intl.formatMessage({ id: "chat.mention.attached", defaultMessage: "Attached" })
  const connectors = intl.formatMessage({ id: "chat.mention.connectors", defaultMessage: "Connectors" })
  const kinds = (elements.length ? 1 : 0) + (files.length ? 1 : 0) + (connectorsOn ? 1 : 0)
  const find = useCallback((query: string): MenuItem[] => {
    const elementItems: MenuItem[] = matchElements(elements, query)
      .map((item) => ({ id: `element:${item.id}`, type: "element", item }))
    const own = files.filter((f) => f.inMessage && fileMatches(f, query))
    const earlier = files.filter((f) => !f.inMessage && fileMatches(f, query)).slice(0, EARLIER_FILES)
    const fileItems: MenuItem[] = [...own, ...earlier].map((file) => ({ id: `file:${file.key}`, type: "file", file }))
    const connectorItems: MenuItem[] = connectorsOn
      ? matchConnectors(choices, query).map((choice) => ({ id: choice.id, type: "connector", choice }))
      : []
    return [...elementItems, ...fileItems, ...connectorItems]
  }, [elements, files, choices, connectorsOn])
  const pick = useCallback((item: MenuItem, value: string, at: TextQuery) => {
    if (item.type === "element") {
      return onPickElement?.(item.item) === false
        ? { value: value.slice(0, at.start) + value.slice(at.end), caret: at.start }
        : replaceQuery(value, at, `@${item.item.slug}`)
    }
    return replaceQuery(value, at, item.type === "file" ? item.file.name : `@${item.choice.slug}`)
  }, [onPickElement])
  const groupOf = useCallback(
    (item: MenuItem) => (item.type === "element" ? elementsLabel : item.type === "file" ? attached : connectors),
    [elementsLabel, attached, connectors],
  )
  const chosenIds = useMemo(
    () => [...chosenElementIds.map((id) => `element:${id}`), ...(panel?.chosenIds ?? [])],
    [chosenElementIds, panel?.chosenIds],
  )

  return (
    <TextMenu
      textareaRef={textareaRef}
      queryAt={queryAt}
      find={find}
      onPick={pick}
      onTextChange={onTextChange}
      chosenIds={chosenIds}
      groupOf={kinds > 1 ? groupOf : undefined}
      disabled={disabled || kinds === 0}
      label={intl.formatMessage({ id: "chat.mention.label", defaultMessage: "Elements, files and connectors" })}
      data-testid="connector-menu"
      renderItem={(item) => item.type === "element" ? (
        <TextMenuRow icon={<ElementThumb item={item.item} />} name={item.item.name} command={`@${item.item.slug}`} description={item.item.text} />
      ) : item.type === "file" ? (
        <TextMenuRow
          icon={<FileIcon file={item.file} />}
          name={item.file.name}
          command=""
          description={item.file.inMessage
            ? intl.formatMessage({ id: "chat.mention.in_message", defaultMessage: "In this message" })
            : intl.formatMessage({ id: "chat.mention.in_chat", defaultMessage: "Earlier in this chat" })}
        />
      ) : (
        <TextMenuRow
          icon={<ToolConnectorLogo logo={item.choice.connection.provider_slug} name={item.choice.connection.name} size="sm" />}
          name={item.choice.connection.name}
          command={`@${item.choice.slug}`}
          description={intl.formatMessage(
            { id: "chat.toolbar.connector_tools", defaultMessage: "{count, plural, one {# tool} other {# tools}}" },
            { count: item.choice.connection.tools.filter((tool) => tool.policy !== "off").length },
          )}
        />
      )}
    />
  )
}

/** A file's small square: its picture, or the mark of its kind. */
function FileIcon({ file }: { file: MentionFile }) {
  const box = "flex size-7 shrink-0 items-center justify-center overflow-hidden rounded-md bg-glass-chip text-dim"
  if (file.kind === "audio") return <span className={box}><AudioLines className="size-4" aria-hidden /></span>
  if (file.kind === "video" || !file.url) return <span className={box}><Film className="size-4" aria-hidden /></span>
  return (
    <span className={box}>
      {/* eslint-disable-next-line @next/next/no-img-element -- a chat file from storage or a local blob */}
      <img src={file.url} alt="" className="size-full object-cover" />
    </span>
  )
}

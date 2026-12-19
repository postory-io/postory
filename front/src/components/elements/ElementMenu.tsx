"use client"

import { useCallback, type RefObject } from "react"
import { useIntl } from "react-intl"

import { slashQueryAt } from "@/components/skills/skillText"
import { TextMenu, TextMenuRow } from "@/components/skills/TextMenu"
import { replaceQuery, type TextQuery } from "@/components/skills/textMenuQuery"
import type { Element } from "@/types/elements"

import { ElementThumb } from "./ElementThumb"
import { elementQueryAt, matchElements } from "./elementTokens"

interface ElementMenuProps {
  textareaRef: RefObject<HTMLTextAreaElement | null>
  items: Element[]
  /** The items already in the text (shown as chosen). */
  chosenIds: string[]
  /** An item picked; `false` refuses it (no room for its skills), and the `@query` only leaves the text. */
  onPick?: (item: Element) => boolean
  onTextChange: (value: string) => void
  disabled?: boolean
}

/** Inside a `/query` ("/($br") the `/` menu is open: never two at once. */
const queryAt = (value: string, caret: number) => (slashQueryAt(value, caret) ? null : elementQueryAt(value, caret))

/**
 * An elements-only `@` menu (on `TextMenu`), where no chat runs: the generate windows' words and a
 * skill's instructions (the chat composer's `@` menu is `ConnectorMenu`, elements first).
 * `@` lists the elements, last used first, the letters after it search them; `@5` opens nothing. A
 * pick puts `@slug` in the text in place of the query.
 */
export function ElementMenu({ textareaRef, items, chosenIds, onPick, onTextChange, disabled = false }: ElementMenuProps) {
  const intl = useIntl()
  const find = useCallback((query: string) => matchElements(items, query), [items])
  const pick = useCallback((item: Element, value: string, at: TextQuery) => (
    onPick?.(item) === false
      ? { value: value.slice(0, at.start) + value.slice(at.end), caret: at.start }
      : replaceQuery(value, at, `@${item.slug}`)
  ), [onPick])

  return (
    <TextMenu
      textareaRef={textareaRef}
      queryAt={queryAt}
      find={find}
      onPick={pick}
      onTextChange={onTextChange}
      chosenIds={chosenIds}
      disabled={disabled}
      label={intl.formatMessage({ id: "elements.menu.label", defaultMessage: "Your elements" })}
      data-testid="element-menu"
      renderItem={(item) => (
        <TextMenuRow icon={<ElementThumb item={item} />} name={item.name} command={`@${item.slug}`} description={item.text} />
      )}
    />
  )
}

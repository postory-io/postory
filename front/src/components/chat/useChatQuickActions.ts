"use client"

import * as React from "react"
import { useIntl } from "react-intl"
import type { DropdownOption } from "@/types/reference"
import { EMOJI_OPTION_LABELS, SIMPLE_EMOJI_OPTIONS } from "@/config/quickActions"
import { quickTranslateSentence } from "./quickTranslateSentence"

/** Tracks only sentences inserted by quick actions; manual edits clear their chips. */
export function useChatQuickActions(message: string, setMessage: (message: string) => void) {
  const intl = useIntl()
  // --- Sentence management for simple mode dropdowns ---
  const [simpleTranslations, setSimpleTranslations] = React.useState<DropdownOption[]>([])
  const [simpleEmoji, setSimpleEmoji] = React.useState<string | null>(null)
  const [simpleCut, setSimpleCut] = React.useState<string | null>(null)
  const [simpleHook, setSimpleHook] = React.useState(false)
  const [simpleCta, setSimpleCta] = React.useState(false)
  const lastTranslationSentenceRef = React.useRef("")
  const lastEmojiSentenceRef = React.useRef("")
  const lastCutSentenceRef = React.useRef("")
  const lastHookSentenceRef = React.useRef("")
  const lastCtaSentenceRef = React.useRef("")
  const messageRef = React.useRef(message)
  React.useLayoutEffect(() => { messageRef.current = message }, [message])
  const isProgrammaticChangeRef = React.useRef(false)

  const replaceSentence = React.useCallback((oldSentence: string, newSentence: string) => {
    let current = messageRef.current
    if (oldSentence && current.includes(oldSentence)) {
      // Off: out goes the sentence with the one newline that joined it; the user's own blank lines stay.
      const joined = "\n" + oldSentence
      current = newSentence
        ? current.replace(oldSentence, newSentence)
        : current.replace(current.includes(joined) ? joined : oldSentence, "").trim()
    } else if (newSentence) {
      current = current.trim()
      current = current.length > 0 ? current + "\n" + newSentence : newSentence
    }
    messageRef.current = current
    isProgrammaticChangeRef.current = true
    setMessage(current)
  }, [setMessage])

  // Deselect quick actions whose tracked sentences were removed by user editing
  React.useEffect(() => {
    if (isProgrammaticChangeRef.current) {
      isProgrammaticChangeRef.current = false
      return
    }
    if (lastTranslationSentenceRef.current && !message.includes(lastTranslationSentenceRef.current)) {
      lastTranslationSentenceRef.current = ""
      setSimpleTranslations([])
    }
    if (lastEmojiSentenceRef.current && !message.includes(lastEmojiSentenceRef.current)) {
      lastEmojiSentenceRef.current = ""
      setSimpleEmoji(null)
    }
    if (lastCutSentenceRef.current && !message.includes(lastCutSentenceRef.current)) {
      lastCutSentenceRef.current = ""
      setSimpleCut(null)
    }
    if (lastHookSentenceRef.current && !message.includes(lastHookSentenceRef.current)) {
      lastHookSentenceRef.current = ""
      setSimpleHook(false)
    }
    if (lastCtaSentenceRef.current && !message.includes(lastCtaSentenceRef.current)) {
      lastCtaSentenceRef.current = ""
      setSimpleCta(false)
    }
  }, [message])

  const handleSimpleToggleTranslation = React.useCallback((translation: DropdownOption, checked: boolean) => {
    const next = checked
      ? [...simpleTranslations, translation]
      : simpleTranslations.filter(t => t.slug !== translation.slug)

    const oldSentence = lastTranslationSentenceRef.current
    // The sentence lands in the user's own message box, so it reads in their language.
    const newSentence = quickTranslateSentence(intl, next)
    lastTranslationSentenceRef.current = newSentence

    setSimpleTranslations(next)
    replaceSentence(oldSentence, newSentence)
  }, [simpleTranslations, replaceSentence, intl])

  const handleSimpleClearTranslations = React.useCallback(() => {
    const old = lastTranslationSentenceRef.current
    lastTranslationSentenceRef.current = ""
    setSimpleTranslations([])
    replaceSentence(old, "")
  }, [replaceSentence])

  const handleSimpleSelectEmoji = React.useCallback((val: string) => {
    const next = simpleEmoji === val ? null : val
    const oldSentence = lastEmojiSentenceRef.current
    const opt = SIMPLE_EMOJI_OPTIONS.find(o => o.value === next)
    // The sentence lands in the user's own message box, so it reads in their language.
    const descriptor = opt ? EMOJI_OPTION_LABELS[opt.value] : undefined
    const label = opt ? (descriptor ? intl.formatMessage(descriptor) : opt.label) : ""
    const newSentence = opt
      ? opt.value === "none"
        ? `${label}.`
        : intl.formatMessage({ id: "chat.quick.emoji_sentence", defaultMessage: "Add {label}." }, { label })
      : ""
    lastEmojiSentenceRef.current = newSentence
    setSimpleEmoji(next)
    replaceSentence(oldSentence, newSentence)
  }, [simpleEmoji, replaceSentence, intl])

  const handleSimpleClearEmoji = React.useCallback(() => {
    const old = lastEmojiSentenceRef.current
    lastEmojiSentenceRef.current = ""
    setSimpleEmoji(null)
    replaceSentence(old, "")
  }, [replaceSentence])

  const handleSimpleSelectCut = React.useCallback((val: string) => {
    const next = simpleCut === val ? null : val
    const oldSentence = lastCutSentenceRef.current
    const newSentence = next
      ? intl.formatMessage(
        { id: "chat.quick.cut_sentence", defaultMessage: "Make it up to {count} characters." },
        { count: Number(next) },
      )
      : ""
    lastCutSentenceRef.current = newSentence
    setSimpleCut(next)
    replaceSentence(oldSentence, newSentence)
  }, [simpleCut, replaceSentence, intl])

  const handleSimpleClearCut = React.useCallback(() => {
    const old = lastCutSentenceRef.current
    lastCutSentenceRef.current = ""
    setSimpleCut(null)
    replaceSentence(old, "")
  }, [replaceSentence])

  const resetSimpleDropdowns = React.useCallback(() => {
    setSimpleTranslations([])
    setSimpleEmoji(null)
    setSimpleCut(null)
    setSimpleHook(false)
    setSimpleCta(false)
    lastTranslationSentenceRef.current = ""
    lastEmojiSentenceRef.current = ""
    lastCutSentenceRef.current = ""
    lastHookSentenceRef.current = ""
    lastCtaSentenceRef.current = ""
  }, [])
  const handleSimpleToggleHook = React.useCallback(() => {
    const next = !simpleHook
    const oldSentence = lastHookSentenceRef.current
    const newSentence = next ? intl.formatMessage({ id: "chat.quick.hook_sentence", defaultMessage: "Rewrite only the opening line to lead with the strongest fact or claim already in this post. Change nothing else and add no new facts." }) : ""
    lastHookSentenceRef.current = newSentence
    setSimpleHook(next)
    replaceSentence(oldSentence, newSentence)
  }, [simpleHook, replaceSentence, intl])

  const handleSimpleToggleCta = React.useCallback(() => {
    const next = !simpleCta
    const oldSentence = lastCtaSentenceRef.current
    const newSentence = next ? intl.formatMessage({ id: "chat.quick.cta_sentence", defaultMessage: "Add one natural call to action at the end that follows from this post. Change nothing else." }) : ""
    lastCtaSentenceRef.current = newSentence
    setSimpleCta(next)
    replaceSentence(oldSentence, newSentence)
  }, [simpleCta, replaceSentence, intl])

  /** The message holds these sentences and nothing of the user's: its language says nothing of theirs. */
  const isReadyText = React.useCallback((text: string) => {
    const sentences = [lastTranslationSentenceRef, lastEmojiSentenceRef, lastCutSentenceRef, lastHookSentenceRef, lastCtaSentenceRef]
      .map((ref) => ref.current).filter(Boolean)
    return sentences.length > 0 && !sentences.reduce((rest, sentence) => rest.replace(sentence, ""), text).trim()
  }, [])

  return {
    resetSimpleDropdowns,
    isReadyText,
    selectedTranslations: simpleTranslations,
    onToggleTranslation: handleSimpleToggleTranslation,
    onClearTranslations: handleSimpleClearTranslations,
    selectedEmoji: simpleEmoji,
    onSelectEmoji: handleSimpleSelectEmoji,
    onClearEmoji: handleSimpleClearEmoji,
    selectedLength: simpleCut,
    onSelectLength: handleSimpleSelectCut,
    onClearLength: handleSimpleClearCut,
    hookActive: simpleHook,
    ctaActive: simpleCta,
    onAddHook: handleSimpleToggleHook,
    onAddCta: handleSimpleToggleCta,
  }
}

"use client"

import * as React from "react"
import { useReferenceData } from "@/hooks/useReferenceData"
import type { DropdownOption, ModelOption } from "@/types/reference"
import type { SessionDetail } from "@/types/session"
import { clearPreferences, loadPreferences, savePreferences } from "@/hooks/chatInputPreferences"
import { onSavedModels, savedTextModel, saveModel } from "@/lib/savedModels"
import type { StudioSurface } from "@/types/studio"
import { listedPostType } from "@/utils/postTypeLabel"
import { isSubscriptionModel, isUnreadySubscriptionModel } from "@/hooks/useModelMenu"

// A model a user may newly pick (composer, regenerate, recreate, post drawer): any
// enabled one, but a local subscription's model only while its section is ready.
export function isPickableModel(m: { slug: string; isDisabled?: boolean; sectionReady?: boolean }): boolean {
  return !m.isDisabled && m.sectionReady !== false
}

// The backend's API default, else the first enabled API model. Subscription choices
// are always explicit. Every mode shares it (modeSlug stays for existing callers).
export function pickDefaultModelForMode(
  models: { slug: string; name: string; isDisabled?: boolean; section?: string }[],
  modeSlug: string | null,
  defaultSlug?: string | null,
): DropdownOption | null {
  const enabled = models.filter(m => !m.isDisabled && !m.section && !isSubscriptionModel(m.slug))
  if (enabled.length === 0) return null
  const pickable = enabled.filter(isPickableModel)
  const pool = pickable.length > 0 ? pickable : enabled
  const chosen = (defaultSlug ? pool.find(m => m.slug === defaultSlug) : undefined) ?? pool[0]
  return { slug: chosen.slug, name: chosen.name }
}

// The model a loaded session's composer shows. An unpicked one was the system's
// choice then: it shows today's default, the model the back resolves it to at send;
// a pick of the user's shows as is. A chat on a local subscription stays on
// it, picked or not and whatever its state: only the user moves it to another model.
export function shownSessionModel(
  model: ModelOption,
  refs: { aiModels: { slug: string; name: string; isDisabled?: boolean; section?: string }[]; defaultModelSlug?: string | null } | null | undefined,
): ModelOption {
  if (model.picked === true || isSubscriptionModel(model.slug) || !refs?.defaultModelSlug || model.slug === refs.defaultModelSlug) return model
  if (refs.aiModels.some(m => m.slug === model.slug && !!m.section)) return model
  const row = refs.aiModels.find(m => m.slug === refs.defaultModelSlug && !m.isDisabled && !m.section && !isSubscriptionModel(m.slug))
  return row ? { slug: row.slug, name: row.name, picked: false } : model
}

// Validate a single option against reference data; a model turned off since it was picked is no choice
function validateOption(
  option: DropdownOption | null,
  validItems: { slug: string; name: string; description?: string | null; isDisabled?: boolean }[]
): DropdownOption | null {
  if (!option) return null
  const found = validItems.find(item => item.slug === option.slug)
  if (!found || found.isDisabled) return null
  const result: DropdownOption = { slug: found.slug, name: found.name }
  if ("description" in found && found.description) result.description = found.description
  return result
}

/** A model known by its slug alone, for {@link validateOption} to name. */
const heldModel = (slug: string | null): DropdownOption | null => (slug ? { slug, name: slug } : null)

// Validate an array of options against reference data
function validateOptions(
  options: DropdownOption[],
  validItems: { slug: string; name: string }[]
): DropdownOption[] {
  return options
    .map(opt => validateOption(opt, validItems))
    .filter((opt): opt is DropdownOption => opt !== null)
}

export interface ChatInputState {
  message: string
  selectedMode: DropdownOption | null
  selectedPostType: DropdownOption | null
  selectedLanguages: DropdownOption[]
  selectedLength: string | null
  selectedModel: ModelOption | null
  /** The main account (the first of `selectedConnectionIds`). */
  selectedConnectionId: string | null
  /** Every account the chat writes for, the main one first (up to five). */
  selectedConnectionIds: string[]
}

export interface ChatInputActions {
  setMessage: React.Dispatch<React.SetStateAction<string>>
  setSelectedMode: (mode: DropdownOption | null) => void
  setSelectedPostType: (size: DropdownOption | null) => void
  setSelectedLanguages: React.Dispatch<React.SetStateAction<DropdownOption[]>>
  toggleLanguage: (option: DropdownOption) => void
  resetMessage: () => void
  setSelectedLength: (length: string | null) => void
  setSelectedModel: (model: ModelOption | null) => void
  /** Picks one main account; the others stay only when it is the current main one. */
  setSelectedConnectionId: (id: string | null) => void
  /** Picks every account at once, the main one first. */
  setSelectedConnectionIds: (ids: string[]) => void
  /** An existing chat's "Write for" is its one account set: its last account can't be unticked. */
  keepOneAccount?: boolean
  /** Back to the defaults; the account too (the automatic one) unless `keepAccounts`. */
  resetToDefaults: (options?: { keepAccounts?: boolean }) => void
  syncFromSession: (session: SessionDetail) => void
}

export interface ChatInputStateResult {
  state: ChatInputState
  actions: ChatInputActions
  referenceData: ReturnType<typeof useReferenceData>["data"]
  isLoadingRefs: boolean
  /** Reads the reference data again (its read failed: there is none, and none is loading). */
  refreshRefs: () => Promise<void>
  // Computed values
  hasOptions: boolean
  canSubmit: boolean
}

export interface UseChatInputStateOptions {
  /**
   * Which composer this is. Scopes the stored preferences per chat product.
   */
  scope?: StudioSurface
  /**
   * The ids of the user's current connections once loaded; null while they load
   * (or when they are never loaded, e.g. an unverified email). The stored account
   * is someone's only if it is found here: the blob is per browser, not per user,
   * and the account may have been deleted since — and the API refuses an id the
   * user does not own. So the stored id waits until this list
   * is known, is restored only if it is in it, and is otherwise dropped from the
   * composer and from storage; any selected id not in it (a carried one) is
   * dropped the same way. Omitted, the stored account is never restored.
   */
  connectionIds?: readonly string[] | null
  /**
   * The account to write for while none is chosen (`autoPickConnectionId`): used
   * once the connections are known, preferences are read, nothing is stored and
   * the user has not chosen — choosing none included, which persists. Only with
   * `connectionIds`, and only if it is one of them.
   */
  autoConnectionId?: string | null
}

export function useChatInputState(
  { scope = "posts", connectionIds, autoConnectionId = null }: UseChatInputStateOptions = {},
): ChatInputStateResult {
  const { data: referenceData, isLoading: isLoadingRefs, refresh: refreshRefs } = useReferenceData()

  const [message, setMessage] = React.useState("")
  const [selectedMode, setSelectedMode] = React.useState<DropdownOption | null>(null)
  // The format as it was set, by whatever path (a pick, the stored one, a session's);
  // read only through `selectedPostType`, which drops a retired slug.
  const [heldPostType, setSelectedPostType] = React.useState<DropdownOption | null>(null)
  const selectedPostType = React.useMemo(
    () => (referenceData ? listedPostType(heldPostType, referenceData.postTypes) : heldPostType),
    [heldPostType, referenceData],
  )
  const [selectedLanguages, setSelectedLanguages] = React.useState<DropdownOption[]>([])
  const [selectedLength, setSelectedLength] = React.useState<string | null>(null)
  const [selectedModel, setSelectedModel] = React.useState<ModelOption | null>(null)
  const [selectedConnectionId, setSelectedConnectionId] = React.useState<string | null>(null)
  // The account read from storage, not yet checked against `connectionIds`: never
  // sent, only kept in storage until it is restored or dropped.
  const [storedConnectionId, setStoredConnectionId] = React.useState<string | null>(null)
  // The chat's other accounts after the main one; read through the known ones below.
  const [extraConnectionIds, setExtraConnectionIds] = React.useState<string[]>([])
  // The user chose to write for no account: no automatic one then (kept in storage).
  const [noAccountChosen, setNoAccountChosen] = React.useState(false)
  // Synced from a session: its own accounts (none included) stand, never the automatic one.
  const [sessionOwnsAccounts, setSessionOwnsAccounts] = React.useState(false)

  // Track if we've initialized from localStorage
  const [hasInitialized, setHasInitialized] = React.useState(false)

  // When true, skip persisting state changes to localStorage (e.g. after syncFromSession)
  const skipPersistRef = React.useRef(false)
  // The latest reference data, for syncFromSession; a session model synced before
  // it loaded waits for it (shownSessionModel needs today's default).
  const referenceDataRef = React.useRef(referenceData)
  const sessionModelRef = React.useRef<ModelOption | null>(null)
  React.useEffect(() => {
    referenceDataRef.current = referenceData
    const model = sessionModelRef.current
    if (!model || !referenceData) return
    sessionModelRef.current = null
    setSelectedModel(prev => (prev?.slug === model.slug ? shownSessionModel(model, referenceData) : prev))
  }, [referenceData])

  // The composer's model setter. A user's new pick of a local subscription model whose
  // section is not ready is refused (its menu shows it unpickable too); the system's own
  // sets (a session, a followed turn, the default) pass as before.
  const pickModel = React.useCallback((model: ModelOption | null) => {
    if (model?.picked === true && isUnreadySubscriptionModel(model.slug, referenceDataRef.current)) return
    setSelectedModel(model)
    // Theirs from now on, in every chat and AI app.
    if (model?.picked === true) void saveModel("text", model.slug)
  }, [])

  // The account's text model changed (an AI app, another chat): a new chat's composer follows; a chat keeps its own
  // (its turn's answer says when its words changed it).
  const fromSessionRef = React.useRef(false)
  React.useEffect(() => onSavedModels(() => {
    const refs = referenceDataRef.current
    if (!refs || fromSessionRef.current) return
    const own = validateOption(heldModel(savedTextModel()), refs.aiModels)
    const next: ModelOption | null = own ? { ...own, picked: true } : pickDefaultModelForMode(refs.aiModels, null, refs.defaultModelSlug)
    if (next) setSelectedModel((prev) => (prev?.slug === next.slug ? prev : next))
  }), [])

  // Load from localStorage and set defaults when reference data loads
  React.useEffect(() => {
    if (!referenceData || hasInitialized) return

    const stored = loadPreferences(scope)
    // The model the account keeps comes before this browser's.
    const own = validateOption(heldModel(savedTextModel()), referenceData.aiModels)
    let hasValidStoredData = false
    let hasStoredPick = false
    let resolvedModeSlug: string | null = null

    if (stored) {
      try {
        // Validate and apply stored preferences. A stored mode the backend no
        // longer lists (e.g. the retired "format") fails validation and falls
        // back to the default mode.
        const validMode = validateOption(stored.selectedMode, referenceData.modes)
        const validPostType = listedPostType(stored.selectedPostType, referenceData.postTypes)
        const validLength = stored.selectedLength ?? null
        // A stored pick stays the user's; a stored model without `picked` was the
        // system's default then, so today's default replaces it (below).
        const storedModel = stored.selectedModel?.picked === true
          ? isSubscriptionModel(stored.selectedModel.slug) ? stored.selectedModel : validateOption(stored.selectedModel, referenceData.aiModels)
          : null
        const validModel: ModelOption | null = storedModel ? { ...storedModel, picked: true } : null
        const validLanguages = validateOptions(stored.selectedLanguages ?? [], referenceData.translations)

        // If we have a valid mode, use stored data
        if (validMode) {
          hasValidStoredData = true
          resolvedModeSlug = validMode.slug
          // eslint-disable-next-line react-hooks/set-state-in-effect -- initialize from browser storage after mount, avoiding hydration mismatch
          setSelectedMode(validMode)
          setSelectedPostType(validPostType)
          setSelectedLength(validLength)
          setSelectedLanguages(validLanguages)
          if (stored.selectedConnectionId) {
            setStoredConnectionId(stored.selectedConnectionId)
            setExtraConnectionIds(stored.extraConnectionIds ?? [])
          } else if (stored.noAccountChosen === true) {
            setNoAccountChosen(true)
          }
          if (validModel && !own) {
            setSelectedModel(validModel)
            hasStoredPick = true
          }
        }
      } catch {
        // On any error during validation, clear storage
        clearPreferences(scope)
      }
    }

    // Set defaults if no valid stored data
    if (!hasValidStoredData) {
      const defaultMode = referenceData.modes[0]
      if (defaultMode) {
        resolvedModeSlug = defaultMode.slug
        setSelectedMode({ slug: defaultMode.slug, name: defaultMode.name })
      }
    }

    if (own) setSelectedModel({ ...own, picked: true })
    // The default model unless a pick of the user's was restored.
    if (!own && !hasStoredPick) {
      const defaultModel = pickDefaultModelForMode(referenceData.aiModels, resolvedModeSlug, referenceData.defaultModelSlug)
      if (defaultModel) setSelectedModel(defaultModel)
    }

    setHasInitialized(true)
  }, [referenceData, hasInitialized, scope])

  // Save preferences to localStorage when they change (after initialization)
  React.useEffect(() => {
    if (!hasInitialized) return

    // Skip saving when state was set by syncFromSession (session-specific, not user prefs)
    if (skipPersistRef.current) {
      skipPersistRef.current = false
      return
    }

    savePreferences(scope, {
      selectedMode,
      // As held, not as listed: the list arriving is no change of the user's to save.
      selectedPostType: heldPostType,
      selectedLength,
      selectedModel,
      selectedLanguages,
      // A composer that never validates keeps the stored account in storage.
      selectedConnectionId: selectedConnectionId ?? storedConnectionId,
      extraConnectionIds,
      noAccountChosen,
    })
  }, [
    hasInitialized,
    scope,
    selectedMode,
    heldPostType,
    selectedLength,
    selectedModel,
    selectedLanguages,
    selectedConnectionId,
    storedConnectionId,
    extraConnectionIds,
    noAccountChosen,
  ])

  // The user's connections, as a stable key: callers pass a fresh array each render.
  const connectionKey = connectionIds == null ? null : connectionIds.join("\n")
  const knownConnectionIds = React.useMemo(
    () => (connectionKey == null ? null : new Set(connectionKey ? connectionKey.split("\n") : [])),
    [connectionKey],
  )

  // Once the connections are known: restore the stored account if it is one of
  // them (unless an account was chosen meanwhile), and drop any id that is not.
  // Adjusted while rendering, so no render ever exposes a dropped id; each drop
  // changes state, so the save effect rewrites storage without it.
  if (
    knownConnectionIds &&
    (storedConnectionId !== null ||
      (selectedConnectionId !== null && !knownConnectionIds.has(selectedConnectionId)))
  ) {
    const kept = selectedConnectionId !== null && knownConnectionIds.has(selectedConnectionId) ? selectedConnectionId : null
    const restored = storedConnectionId !== null && knownConnectionIds.has(storedConnectionId) ? storedConnectionId : null
    setStoredConnectionId(null)
    if (kept ?? restored) {
      setSelectedConnectionId(kept ?? restored)
    } else {
      // The main account is gone (deleted, or on a network closed to the user):
      // the next of its accounts still known leads; none left, the automatic one (below).
      const next = extraConnectionIds.filter((id) => knownConnectionIds.has(id))
      setExtraConnectionIds(next.slice(1))
      setSelectedConnectionId(next[0] ?? null)
    }
  } else if (
    // Nothing stored, nothing chosen: the automatic account (a newcomer's first
    // chat writes for one of their accounts). Only after the stored one is read,
    // so it never shadows a stored choice.
    knownConnectionIds &&
    hasInitialized &&
    selectedConnectionId === null &&
    storedConnectionId === null &&
    !noAccountChosen &&
    !sessionOwnsAccounts &&
    autoConnectionId !== null &&
    knownConnectionIds.has(autoConnectionId)
  ) {
    setExtraConnectionIds([])
    setSelectedConnectionId(autoConnectionId)
  }

  // An explicit choice supersedes the stored account. Another main account (or
  // none) drops the others; the same one keeps them.
  const selectConnection = React.useCallback((id: string | null) => {
    setStoredConnectionId(null)
    setNoAccountChosen(id === null)
    if (id !== selectedConnectionId) setExtraConnectionIds([])
    setSelectedConnectionId(id)
  }, [selectedConnectionId])
  const applyConnections = React.useCallback((ids: string[]) => {
    setStoredConnectionId(null)
    setSelectedConnectionId(ids[0] ?? null)
    setExtraConnectionIds(ids.slice(1).filter((id, i, all) => id !== ids[0] && all.indexOf(id) === i))
  }, [])
  const selectConnections = React.useCallback((ids: string[]) => {
    setNoAccountChosen(ids.length === 0)
    applyConnections(ids)
  }, [applyConnections])
  const selectedConnectionIds = React.useMemo(
    () => selectedConnectionId
      ? [selectedConnectionId, ...extraConnectionIds.filter((id) => !knownConnectionIds || knownConnectionIds.has(id))]
      : [],
    [selectedConnectionId, extraConnectionIds, knownConnectionIds],
  )

  // Get the slug for the selected mode (for conditional logic)
  const selectedModeSlug = selectedMode?.slug ?? null

  // Track previous mode to detect changes
  const prevModeRef = React.useRef<DropdownOption | null>(null)

  // Reset dependent state and clear localStorage when mode changes
  React.useEffect(() => {
    const modeActuallyChanged = prevModeRef.current && prevModeRef.current.slug !== selectedMode?.slug

    prevModeRef.current = selectedMode

    // Only reset dependent state when mode actually changes, not on initial load
    if (!modeActuallyChanged) return

    // Clear localStorage when mode changes
    if (hasInitialized) {
      clearPreferences(scope)
    }

    // Clear all dependent state when mode changes (keep account selection)
    setSelectedPostType(null)
    setSelectedLength(null)
    setSelectedLanguages([])
  }, [selectedModeSlug, selectedMode, hasInitialized, scope])


  // Computed values
  const hasOptions = !!selectedPostType

  // Mode-aware canSubmit:
  // - Create mode: always can submit; an empty Send is the Recreate button's turn
  //   (intent "recreate", built by the studio page's handleSendMessage)
  // - Other modes: require message text
  // Also check mode name for robustness (before slug is resolved)
  const isCreateMode = selectedModeSlug === "auto"
  const canSubmit = isCreateMode ? true : !!message.trim()

  const resetMessage = React.useCallback(() => {
    setMessage("")
  }, [])

  // Toggle language selection (max 5)
  const toggleLanguage = React.useCallback((option: DropdownOption) => {
    setSelectedLanguages(prev => {
      const exists = prev.some(item => item.slug === option.slug)
      if (exists) {
        return prev.filter(item => item.slug !== option.slug)
      }
      if (prev.length >= 5) {
        return prev
      }
      return [...prev, option]
    })
  }, [])

  // Reset all selections to defaults (first mode, that mode's default model,
  // clear everything else)
  const resetToDefaults = React.useCallback((options?: { keepAccounts?: boolean }) => {
    if (!referenceData) return
    const defaultMode = referenceData.modes.length > 0
      ? { slug: referenceData.modes[0].slug, name: referenceData.modes[0].name }
      : null
    // Set prevModeRef to prevent the mode-change useEffect from double-clearing
    prevModeRef.current = defaultMode
    setSelectedMode(defaultMode)
    setSelectedPostType(null)
    setSelectedLanguages([])
    setSelectedLength(null)
    if (!options?.keepAccounts) {
      // The default account is the automatic one, picked again (above).
      selectConnection(null)
      setNoAccountChosen(false)
    }
    const defaultModel = pickDefaultModelForMode(referenceData.aiModels, defaultMode?.slug ?? null, referenceData.defaultModelSlug)
    if (defaultModel) setSelectedModel(defaultModel)
  }, [referenceData, selectConnection])

  // Sync all config fields from a loaded session atomically (without triggering mode-change reset)
  // Sets skipPersistRef so session-specific data doesn't pollute localStorage
  const syncFromSession = React.useCallback((session: SessionDetail) => {
    skipPersistRef.current = true
    fromSessionRef.current = true
    // The session is now the source of truth for this composer, so close the
    // localStorage init effect: it and the session GET are in flight together,
    // and when the session wins the race the effect would otherwise overwrite
    // this config with the user's global defaults. Since a message now ships
    // the composer's empty values as explicit clears, that race would not just
    // send stale settings — it would wipe the session's real ones.
    setHasInitialized(true)
    if (session.mode) {
      // Set prevModeRef before changing mode to prevent the useEffect from clearing dependent state
      prevModeRef.current = session.mode
      setSelectedMode(session.mode)
    }
    if (session.model) {
      setSelectedModel(shownSessionModel(session.model, referenceDataRef.current))
      sessionModelRef.current = referenceDataRef.current ? null : session.model
    }
    setSelectedPostType(session.postType ?? null)
    setSelectedLanguages(session.languages ?? [])
    setSelectedLength(session.charLimit != null ? String(session.charLimit) : null)
    // The session's own accounts, server-owned: they replace the stored ones. A
    // session with none is no choice of the user's: the stored "none" stays as it was.
    const ids = session.socialConnectionIds?.length ? session.socialConnectionIds : [session.socialConnectionId]
    setSessionOwnsAccounts(true)
    applyConnections(ids.filter((id): id is string => !!id))
  }, [applyConnections])

  return {
    state: {
      message,
      selectedMode,
      selectedPostType,
      selectedLanguages,
      selectedLength,
      selectedModel,
      selectedConnectionId,
      selectedConnectionIds,
    },
    actions: {
      setMessage,
      setSelectedMode,
      setSelectedPostType,
      setSelectedLanguages,
      toggleLanguage,
      resetMessage,
      setSelectedLength,
      setSelectedModel: pickModel,
      setSelectedConnectionId: selectConnection,
      setSelectedConnectionIds: selectConnections,
      resetToDefaults,
      syncFromSession,
    },
    referenceData,
    isLoadingRefs,
    refreshRefs,
    hasOptions,
    canSubmit,
  }
}

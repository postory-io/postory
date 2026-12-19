import { safeLocalStorage } from "@/lib/safeStorage"
import type { DropdownOption, ModelOption } from "@/types/reference"
import type { StudioSurface } from "@/types/studio"

/**
 * The composer's preferences in localStorage, per chat product (split out of
 * `useChatInputState` on the 500-line rule).
 */

// localStorage key and version for schema changes. The key is scoped per surface,
// so two chat products never overwrite each other's preferences.
const STORAGE_KEY_BASE = "chatInputPreferences"
const storageKey = (scope: StudioSurface) =>
  scope === "posts" ? STORAGE_KEY_BASE : `${STORAGE_KEY_BASE}:${scope}`
// 19: ChatGPT replaced "first enabled model" as the default and Gemini 3 Flash
// was retired. Without the bump, every existing browser keeps the model its old
// default stored — including the retired one, which the dropdown no longer
// lists — and never sees the new default.
// 20: the account-analyze mode was removed; a browser holding it as its stored
// mode would otherwise keep sending a slug the backend no longer knows.
// 21: Claude Sonnet 5.5 replaced ChatGPT as the default; without the bump every
// existing browser keeps the ChatGPT its old default stored.
const STORAGE_VERSION = 21

export interface StoredPreferences {
  version: number
  selectedMode: DropdownOption | null
  selectedPostType: DropdownOption | null
  selectedLength: string | null
  selectedModel: ModelOption | null
  selectedLanguages: DropdownOption[]
  selectedConnectionId?: string | null
  /** The chat's other accounts after the main one (several-account Studio chats). */
  extraConnectionIds?: string[]
  /** The user chose to write for no account: the composer then picks none automatically. */
  noAccountChosen?: boolean
}

export function savePreferences(scope: StudioSurface, prefs: Omit<StoredPreferences, "version">): void {
  try {
    const data: StoredPreferences = { ...prefs, version: STORAGE_VERSION }
    safeLocalStorage.setItem(storageKey(scope), JSON.stringify(data))
  } catch {
    // Silently fail on storage errors
  }
}

export function loadPreferences(scope: StudioSurface): StoredPreferences | null {
  try {
    const stored = safeLocalStorage.getItem(storageKey(scope))
    if (!stored) return null
    const parsed = JSON.parse(stored) as StoredPreferences
    // Version mismatch - clear and return null
    if (parsed.version !== STORAGE_VERSION) {
      safeLocalStorage.removeItem(storageKey(scope))
      return null
    }
    return parsed
  } catch {
    // On any error, clear storage and return null
    try {
      safeLocalStorage.removeItem(storageKey(scope))
    } catch {
      // Ignore
    }
    return null
  }
}

export function clearPreferences(scope: StudioSurface): void {
  try {
    safeLocalStorage.removeItem(storageKey(scope))
  } catch {
    // Ignore
  }
}

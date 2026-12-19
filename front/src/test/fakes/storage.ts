/**
 * localStorage fakes.
 *
 * `lib/safeStorage.ts` exists because storage THROWS in the X and Facebook
 * in-app browsers and in strict privacy mode — a bare read there took down whole
 * pages. `failingLocalStorage()` reproduces that, and it is the only way to test
 * that a provider degrades instead of exploding.
 */
import { vi, type Mock } from "vitest";

export interface FailingStorage {
  restore: () => void;
  getItem: Mock;
  setItem: Mock;
}

export type FailMode = "throw-on-access" | "throw-on-write" | "null-storage";

/**
 * Replace `window.localStorage` with something hostile.
 *  - `throw-on-access`: the PROPERTY getter throws (SecurityError) — the WebView case.
 *  - `throw-on-write`: reads work, `setItem` throws (quota exceeded).
 *  - `null-storage`: the property is `null` — strict privacy mode.
 */
export function failingLocalStorage(mode: FailMode = "throw-on-write"): FailingStorage {
  const original = Object.getOwnPropertyDescriptor(window, "localStorage");
  const getItem = vi.fn(() => null);
  const setItem = vi.fn(() => {
    throw new DOMException("QuotaExceededError", "QuotaExceededError");
  });

  if (mode === "throw-on-access") {
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      get() {
        throw new DOMException("The operation is insecure.", "SecurityError");
      },
    });
  } else if (mode === "null-storage") {
    Object.defineProperty(window, "localStorage", { configurable: true, value: null });
  } else {
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      value: { getItem, setItem, removeItem: vi.fn(), clear: vi.fn(), key: vi.fn(), length: 0 },
    });
  }

  return {
    getItem,
    setItem,
    restore() {
      if (original) Object.defineProperty(window, "localStorage", original);
    },
  };
}

/** Seed keys and return a reader, so a test declares storage state in one line. */
export function seedStorage(entries: Record<string, unknown>): void {
  for (const [key, value] of Object.entries(entries)) {
    localStorage.setItem(key, typeof value === "string" ? value : JSON.stringify(value));
  }
}

export function readStorage<T = unknown>(key: string): T | null {
  const raw = localStorage.getItem(key);
  if (raw === null) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return raw as unknown as T;
  }
}

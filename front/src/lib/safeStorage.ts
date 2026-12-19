// Safe wrappers around Web Storage (localStorage / sessionStorage).
//
// Why this exists: in restricted environments — the X/Twitter & Facebook
// in-app browsers (Android WebViews), strict privacy modes, and disabled-cookie
// setups — `window.localStorage` / `window.sessionStorage` can be `null` or
// throw a SecurityError on access. A bare `localStorage.getItem(...)` then
// throws "Cannot read properties of null (reading 'getItem')", and because most
// reads happen in mount effects of always-on providers, the throw propagates to
// the global error boundary and takes down the whole page (e.g. blog posts
// opened from inside the X app).
//
// These wrappers degrade gracefully: reads return `null`, writes/removes no-op.
// A `typeof window === "undefined"` check also keeps them SSR-safe, so callers
// no longer need their own guard.

type StorageKind = "local" | "session";

function getStore(kind: StorageKind): Storage | null {
  if (typeof window === "undefined") return null;
  try {
    // Accessing the property itself can throw (SecurityError) in some WebViews,
    // hence the try/catch around the access — not just the method calls.
    const store = kind === "local" ? window.localStorage : window.sessionStorage;
    return store ?? null;
  } catch {
    return null;
  }
}

function createSafeStorage(kind: StorageKind) {
  return {
    getItem(key: string): string | null {
      try {
        return getStore(kind)?.getItem(key) ?? null;
      } catch {
        return null;
      }
    },
    setItem(key: string, value: string): void {
      try {
        getStore(kind)?.setItem(key, value);
      } catch {
        // Storage unavailable or quota exceeded — silently ignore.
      }
    },
    /**
     * Same write, but reports whether it actually landed — `true` when
     * persisted, `false` when the store is missing (the null-store WebView case,
     * which throws nothing at all) or the write threw (quota / SecurityError).
     * Still never throws. For UI preferences a lost write is harmless and
     * `setItem` stays the right call; for the auth token it is an unbreakable
     * login loop the user can't escape, so that caller must be able to see it.
     */
    setItemChecked(key: string, value: string): boolean {
      try {
        const store = getStore(kind);
        if (!store) return false;
        store.setItem(key, value);
        return true;
      } catch {
        return false;
      }
    },
    removeItem(key: string): void {
      try {
        getStore(kind)?.removeItem(key);
      } catch {
        // Storage unavailable — silently ignore.
      }
    },
    /** Every key held (none when the store is unavailable), for removing a family of keys. */
    keys(): string[] {
      try {
        const store = getStore(kind);
        return store ? Array.from({ length: store.length }, (_, i) => store.key(i)).filter((key) => key !== null) : [];
      } catch {
        return [];
      }
    },
  };
}

export const safeLocalStorage = createSafeStorage("local");
export const safeSessionStorage = createSafeStorage("session");

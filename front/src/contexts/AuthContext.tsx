"use client";

import {
  createContext,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { GoogleAuthRequest, TokenResponse, UserResponse } from "@/types/auth";
import {
  getMe,
  isAccountDeletionRunning,
  login as authLogin,
  logout as authLogout,
  googleAuth as authGoogleAuth,
} from "@/services/auth";
import {
  ApiError,
  clearAuthToken,
  getAuthToken,
  markFullPageNavigation,
  setAuthToken,
  setSessionRefusedHandler,
} from "@/services/api";
import {
  type StoredAccount,
  STORED_ACCOUNTS_KEY,
  clearStoredAccounts,
  findStoredAccountByToken,
  getStoredAccount,
  listStoredAccounts,
  removeStoredAccount,
  upsertStoredAccount,
} from "@/services/storedAccounts";
import { analyticsPerson, applyRecordingPolicy } from "@/lib/analyticsSessionRecording";
import { identifyWhenReady, resetWhenReady } from "@/lib/analyticsReady";
import analytics from "@/lib/analytics";
import { refreshSavedModels, syncSavedModels } from "@/lib/savedModels";
import { dropUnsentExcept } from "@/lib/unsentDraft";
import { markAccountDeleted, withAccountDeletedFlag } from "@/lib/accountDeletedFlag";

export interface UserStatusInfo {
  type: "banned" | "suspended";
  reason: string;
  /** True when a paid subscription was paused because of the block. */
  subscriptionPaused: boolean;
}

export interface LogoutOptions {
  signedOutTo?: string;
  accountDeleted?: boolean;
}

export interface AuthContextType {
  user: UserResponse | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  userStatus: UserStatusInfo | null;
  storedAccounts: StoredAccount[];
  /** `next`: the login page's safe ?next, the welcome's exit if it is still pending. */
  login: (email: string, password: string, next?: string | null) => Promise<TokenResponse>;
  loginWithGoogle: (data: GoogleAuthRequest) => Promise<TokenResponse>;
  /** Sign out of the active account; the next stored one takes over at /app.
   *  `signedOutTo`: where to land when no account remains (default: the route
   *  guard's /login?next=…). `accountDeleted`: the landing, either one, carries
   *  the flag that shows "Account deleted." there. Call it as `() => logout()`
   *  from a handler. */
  logout: (options?: LogoutOptions) => void;
  /** Switch the active token to a stored account and reload to /app. */
  switchAccount: (userId: string) => void;
  /** Remove an account from the stored list. If it's the active one, falls
   *  through to the same cascade as logout (switch to next or sign out). */
  removeAccount: (userId: string) => void;
  refreshUser: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextType | undefined>(
  undefined
);

interface AuthProviderProps {
  children: React.ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const [user, setUser] = useState<UserResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [userStatus, setUserStatus] = useState<UserStatusInfo | null>(null);
  const [storedAccounts, setStoredAccounts] = useState<StoredAccount[]>([]);

  const isAuthenticated = useMemo(() => user !== null, [user]);

  const refreshStoredAccounts = useCallback(() => {
    setStoredAccounts(listStoredAccounts());
  }, []);

  const handleUserData = useCallback(
    (userData: UserResponse) => {
      // Another account's unsent messages leave this tab with it.
      dropUnsentExcept(userData.id);
      if (userData.status === "banned" || userData.status === "suspended") {
        setUserStatus({
          type: userData.status,
          reason: userData.status_reason || "",
          subscriptionPaused: userData.subscription_paused ?? false,
        });
        setUser(null);
      } else {
        setUserStatus(null);
        // Before the app draws its pickers: they read what this puts in the browser's memory.
        syncSavedModels(userData.id, userData.ai_models);
        setUser(userData);

        // Mirror this account into the stored-accounts list so it shows up in
        // the switcher. Active token is whatever's currently in auth_token.
        const token = getAuthToken();
        if (token) {
          const existing = getStoredAccount(userData.id);
          upsertStoredAccount({
            userId: userData.id,
            email: userData.email,
            name: userData.name,
            avatarUrl: userData.avatar_url,
            token,
            addedAt: existing?.addedAt ?? Date.now(),
            isAdmin: userData.is_admin,
          });
          refreshStoredAccounts();
        }

        // Queued, not called: `/me` usually resolves before the deferred init
        // (2 s on iOS, no requestIdleCallback), and 1.418.x drops an
        // identify-before-init silently (lib/analyticsReady).
        identifyWhenReady(userData.id, {
          email: userData.email,
          name: userData.name ?? undefined,
          ...analyticsPerson(userData),
        });
        applyRecordingPolicy(userData);
      }
    },
    [refreshStoredAccounts]
  );

  // A model named in Claude, ChatGPT or another tab shows here when the user comes back to this one.
  const signedIn = user !== null;
  useEffect(() => {
    if (!signedIn) return;
    const look = () => { if (document.visibilityState === "visible") void refreshSavedModels({ soon: true }); };
    document.addEventListener("visibilitychange", look);
    window.addEventListener("focus", look);
    return () => {
      document.removeEventListener("visibilitychange", look);
      window.removeEventListener("focus", look);
    };
  }, [signedIn]);

  const refreshUser = useCallback(async () => {
    try {
      const userData = await getMe();
      handleUserData(userData);
    } catch (error) {
      // Only clear user on auth errors, not temporary failures
      if (error instanceof ApiError && error.status === 401) {
        setUser(null);
      }
    }
  }, [handleUserData]);

  const login = useCallback(
    async (email: string, password: string, next?: string | null) => {
      // authLogin stores the token
      const response = await authLogin(email, password, next);
      // Fetch user data after successful login
      await refreshUser();
      analytics.capture("user_logged_in", { method: "email" });
      return response;
    },
    [refreshUser]
  );

  const loginWithGoogle = useCallback(
    async (data: GoogleAuthRequest) => {
      // authGoogleAuth stores the token
      const response = await authGoogleAuth(data);
      // Fetch user data after successful login
      await refreshUser();
      // user_registered is captured server-side; only track logins here
      if (!response.is_new_user) {
        analytics.capture("user_logged_in", { method: "google" });
      }
      return response;
    },
    [refreshUser]
  );

  const logout = useCallback(({ signedOutTo, accountDeleted }: LogoutOptions = {}) => {
    analytics.capture("user_logged_out");
    dropUnsentExcept(null);
    // Also drops an identity still waiting for init (lib/analyticsReady).
    resetWhenReady();
    // With no user loaded (the banned screen, an exhausted retry ladder) the
    // account being left is the stored one holding the active token: without
    // this it would be "the next account" and switched straight back to.
    const currentId = user?.id ?? findStoredAccountByToken(getAuthToken() ?? "")?.userId;
    authLogout();

    let remaining = listStoredAccounts();
    if (currentId) {
      remaining = removeStoredAccount(currentId);
    }
    refreshStoredAccounts();

    // Cascade: if there's another stored account, switch to it; otherwise
    // do a clean sign-out and let the route guard send us to /login — or,
    // given a landing, leave for it before the guard can run (the user stays
    // in state until the page unloads, so the guard never sees signed-out).
    const next = remaining[0];
    if (!next && signedOutTo) {
      clearAuthToken();
      clearStoredAccounts();
      markFullPageNavigation();
      // The landing's toast needs this one-time marker beside the URL flag:
      // the flag alone is forgeable by any link.
      if (accountDeleted) markAccountDeleted();
      window.location.replace(accountDeleted ? withAccountDeletedFlag(signedOutTo) : signedOutTo);
      return;
    }

    setUser(null);
    setUserStatus(null);

    if (next) {
      setAuthToken(next.token);
      markFullPageNavigation();
      if (accountDeleted) markAccountDeleted();
      window.location.assign(accountDeleted ? withAccountDeletedFlag("/app") : "/app");
    } else {
      clearAuthToken();
      clearStoredAccounts();
    }
  }, [user, refreshStoredAccounts]);

  const switchAccount = useCallback((userId: string) => {
    const target = getStoredAccount(userId);
    if (!target) return;
    dropUnsentExcept(userId);
    setAuthToken(target.token);
    // Full reload so all in-memory state (sidebar sessions, drafts, queries)
    // is rebuilt against the new identity — no leakage between accounts.
    markFullPageNavigation();
    window.location.assign("/app");
  }, []);

  const removeAccount = useCallback(
    (userId: string) => {
      // Removing the active account = same cascade as logout.
      if (user?.id === userId) {
        logout();
        return;
      }
      removeStoredAccount(userId);
      refreshStoredAccounts();
    },
    [user, logout, refreshStoredAccounts]
  );

  // Auto-fetch user on mount if token exists, with retry for temporary errors
  const retryTimeoutRef = useRef<ReturnType<typeof setTimeout>>(undefined);

  useEffect(() => {
    refreshStoredAccounts();

    const initAuth = async (retryCount = 0) => {
      const token = getAuthToken();
      if (!token) {
        setIsLoading(false);
        return;
      }

      try {
        const userData = await getMe();
        handleUserData(userData);
        setIsLoading(false);
      } catch (error) {
        // 401 means the token is truly invalid — stop retrying. If the
        // expired token belonged to a stored account, drop it. Then try
        // remaining stored tokens IN-MEMORY before falling back to a
        // page navigation — avoids a chain of full reloads when several
        // stored sessions have expired (e.g., after a long absence).
        if (error instanceof ApiError && error.status === 401) {
          let activeToken = token;
          let remaining = listStoredAccounts();

          while (true) {
            const orphan = remaining.find((a) => a.token === activeToken);
            if (orphan) {
              remaining = removeStoredAccount(orphan.userId);
            }

            const next = remaining[0];
            if (!next) {
              clearAuthToken();
              refreshStoredAccounts();
              setUser(null);
              setIsLoading(false);
              return;
            }

            // Try the next candidate token in-place — no reload yet.
            setAuthToken(next.token);
            activeToken = next.token;
            try {
              const nextUser = await getMe();
              handleUserData(nextUser);
              refreshStoredAccounts();
              setIsLoading(false);
              return;
            } catch (nextErr) {
              if (nextErr instanceof ApiError && nextErr.status === 401) {
                // Drop this candidate too, then try the next on the next loop iteration.
                continue;
              }
              // Transient error on the next token — surface as unauthenticated
              // rather than spinning forever; user can re-auth.
              setUser(null);
              setIsLoading(false);
              return;
            }
          }
        }

        // For network errors or 5xx — backend is likely temporarily down
        // Retry up to 5 times with increasing delay (2s, 4s, 8s, 16s, 32s)
        if (retryCount < 5) {
          const delay = Math.min(2000 * Math.pow(2, retryCount), 32000);
          retryTimeoutRef.current = setTimeout(
            () => initAuth(retryCount + 1),
            delay
          );
        } else {
          // Exhausted retries — give up but keep the token.
          // The user just spent ~62s on a spinner and lands on the login
          // screen as if signed out, and during a backend outage that happens to
          // everyone at once. The 5xx that caused it is invisible: a gateway
          // 502/503/504 on GET /api/auth/me never reaches the backend's handler,
          // and reportClientError skips every ApiError. ErrorReporter forwards
          // this console.error to product analytics; it can fire at most once per page load.
          console.error(
            "auth bootstrap exhausted after 5 retries — signing out",
            error
          );
          setUser(null);
          setIsLoading(false);
        }
      }
    };

    initAuth();

    return () => {
      if (retryTimeoutRef.current) clearTimeout(retryTimeoutRef.current);
    };
    // Mount-only init. `handleUserData` and `refreshStoredAccounts` are
    // stable useCallback identities; depending on them would re-run init
    // on every render with no benefit. If either grows real dependencies,
    // revisit and either move them inside or split the effect.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The account this tab shows, for the cross-tab listener below (its closure
  // would otherwise hold the first render's user).
  const shownUserIdRef = useRef<string | null>(null);
  useEffect(() => {
    shownUserIdRef.current = user?.id ?? null;
  }, [user]);

  // Cross-tab sync: if another tab swaps the active token or mutates the
  // stored-accounts list, reload so this tab doesn't keep showing a stale
  // identity (data leakage risk). One exception: a new token for the SAME
  // account this tab shows (its email verified in another tab, a password
  // change there) refreshes the user in place, so the tab keeps its route and
  // its in-memory work — an unsent composer. "Same"
  // is the id /me returns for the new token; anything else — another account,
  // a removed token, a failed /me, the token moving again meanwhile — reloads.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const refreshSameUserInPlace = async (newToken: string) => {
      const shownId = shownUserIdRef.current;
      if (!shownId || getAuthToken() !== newToken) return false;
      // A remembered account's token (switchAccount, the logout cascade) names
      // its owner already: another account reloads at once, with no window in
      // which this tab's requests carry its token under the old account's UI.
      const known = findStoredAccountByToken(newToken);
      if (known && known.userId !== shownId) return false;
      try {
        const userData = await getMe();
        if (userData.id !== shownId || getAuthToken() !== newToken) return false;
        handleUserData(userData);
        return true;
      } catch {
        return false;
      }
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === "auth_token" && e.newValue !== e.oldValue) {
        const newToken = e.newValue;
        if (!newToken) {
          dropUnsentExcept(null);
          window.location.reload();
          return;
        }
        void refreshSameUserInPlace(newToken).then((done) => {
          if (!done) window.location.reload();
        });
      } else if (e.key === STORED_ACCOUNTS_KEY) {
        refreshStoredAccounts();
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [handleUserData, refreshStoredAccounts]);

  // A request's token refused mid-session (a tab open when its
  // 30-day token expired polled 401s for 40 minutes, every read empty, never
  // signed out). Ask /auth/me with that token: refused there too, the session
  // is dead — reload into the boot cascade above (the next stored account,
  // else sign-in). /me answering means a route refused a live session: that
  // is a defect, reported once per request shape. While no user is shown the
  // boot cascade owns every 401; a token that already moved is the storage
  // listener's.
  useEffect(() => {
    let checking = false;
    let liveToken: string | null = null;
    let liveAt = 0;
    const reported = new Set<string>();
    const reportLiveRefusal = (method: string, endpoint: string) => {
      const shape = `${method} ${endpoint.split("?")[0]}`;
      if (reported.has(shape)) return;
      reported.add(shape);
      console.error("A live session was refused:", new Error(`${shape} → 401`));
    };
    setSessionRefusedHandler(({ token, method, endpoint }) => {
      if (!shownUserIdRef.current || token !== getAuthToken()) return;
      // /auth/me's own 401 is its caller's (the boot cascade, the storage
      // listener, refreshUser, this check): each already acts on it.
      if (endpoint.startsWith("/api/auth/me")) return;
      // Deleting the account refuses its token before the DELETE answers: a
      // reload here aborts it and lands on sign-in, not on "Account deleted.".
      // Its caller's logout owns that landing.
      if (isAccountDeletionRunning()) return;
      if (token === liveToken && Date.now() - liveAt < 60_000) {
        reportLiveRefusal(method, endpoint);
        return;
      }
      if (checking) return;
      checking = true;
      getMe()
        .then(
          () => {
            liveToken = token;
            liveAt = Date.now();
            reportLiveRefusal(method, endpoint);
          },
          (error: unknown) => {
            if (isAccountDeletionRunning()) return;
            if (error instanceof ApiError && error.status === 401 && getAuthToken() === token) {
              window.location.reload();
            }
          },
        )
        .finally(() => {
          checking = false;
        });
    });
    return () => setSessionRefusedHandler(null);
  }, []);

  const value = useMemo(
    () => ({
      user,
      isAuthenticated,
      isLoading,
      userStatus,
      storedAccounts,
      login,
      loginWithGoogle,
      logout,
      switchAccount,
      removeAccount,
      refreshUser,
    }),
    [
      user,
      isAuthenticated,
      isLoading,
      userStatus,
      storedAccounts,
      login,
      loginWithGoogle,
      logout,
      switchAccount,
      removeAccount,
      refreshUser,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

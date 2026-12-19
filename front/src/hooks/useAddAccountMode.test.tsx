/**
 * The ten-account cap on `/login?addAccount=1`.
 *
 * The end-to-end flow lives in `addAccountMode.integration.test.tsx`; this file
 * covers the branches that are hard to reach through a real login — a rollback
 * with no previous session, a `refreshUser()` that fails mid-rollback, and the
 * Google flow, whose snapshot has to be taken at CLICK time because by the time
 * the popup resolves the stored-account list has already been mutated.
 *
 * The cap is a UX guardrail, not a security boundary (the comment in the hook
 * says so): a user can edit localStorage. Nothing here should be read as a
 * privilege check.
 */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { getAuthToken } from "@/services/api";
import { listStoredAccounts, MAX_ACCOUNTS, STORED_ACCOUNTS_KEY } from "@/services/storedAccounts";
import { makeStoredAccount, seedStoredAccounts } from "@/test/factories/user";
import { makeAuthValue } from "@/test/render/providers";
import { setSearchParams } from "@/test/setup";
import type { StoredAccount } from "@/services/storedAccounts";

import { AddAccountCapError, useAddAccountMode } from "./useAddAccountMode";

const refreshUser = vi.fn(async () => {});

/** A browser that already keeps as many accounts as it may. */
const full = () => Array.from({ length: MAX_ACCOUNTS }, () => makeStoredAccount());

/**
 * The mode is on only when the CONTEXT holds a stored account. That is
 * independent of the localStorage list the cap itself reads (`finalize` works
 * off the snapshot), which is what the seeds below set up.
 */
function mount(storedAccounts: StoredAccount[] = [makeStoredAccount()]) {
  return renderHook(() => useAddAccountMode(), {
    wrapper: ({ children }) => (
      <AuthContext.Provider value={makeAuthValue({ refreshUser, storedAccounts })}>
        {children}
      </AuthContext.Provider>
    ),
  });
}

/** The state right after a successful login added `incoming` to the browser. */
function afterLoginWith(previous: StoredAccount[], incoming: StoredAccount) {
  seedStoredAccounts([...previous, incoming], incoming.userId);
  return { previousToken: previous[0]?.token ?? null, previousAccounts: previous };
}

beforeEach(() => {
  refreshUser.mockClear();
  refreshUser.mockResolvedValue(undefined);
  setSearchParams({ addAccount: "1" });
});

describe("isAddAccountMode", () => {
  it.each([
    [{ addAccount: "1" }, true],
    [{}, false],
    [{ addAccount: "0" }, false],
    [{ addAccount: "true" }, false],
  ])("%j → %s", (params, expected) => {
    setSearchParams(params as Record<string, string>);
    const { result } = mount();

    expect(result.current.isAddAccountMode).toBe(expected);
  });

  it("is off when the browser keeps no account to add one to", () => {
    const { result } = mount([]);

    expect(result.current.isAddAccountMode).toBe(false);
  });
});

describe("finalize", () => {
  it("restores the account list even when there was no session to return to", async () => {
    // Signing in from a signed-out browser that still remembers its accounts:
    // there is no previous token to put back, but the list must survive.
    const previous = full();
    const incoming = makeStoredAccount();
    seedStoredAccounts([...previous, incoming], incoming.userId);
    const snap = { previousToken: null, previousAccounts: previous };
    const { result } = mount();

    await expect(
      act(async () => {
        await result.current.finalize(snap);
      }),
    ).rejects.toBeInstanceOf(AddAccountCapError);

    expect(listStoredAccounts().map((a) => a.userId)).toEqual(
      previous.map((a) => a.userId),
    );
    expect(getAuthToken()).toBe(incoming.token);
  });

  it("lets a tenth account in — the cap is 10, not 9", async () => {
    const previous = full().slice(1);
    const snap = afterLoginWith(previous, makeStoredAccount());
    const { result } = mount();

    await act(async () => {
      await result.current.finalize(snap);
    });

    expect(listStoredAccounts()).toHaveLength(MAX_ACCOUNTS);
  });


  it("restores the exact list it snapshotted, not just 'minus the new one'", async () => {
    // Another tab added an account while this one sat on the login form. Simply
    // dropping the account we just created leaves that one behind and the
    // browser over the cap — the whole point of replacing the list wholesale.
    const previous = full();
    const otherTab = makeStoredAccount();
    const incoming = makeStoredAccount();
    seedStoredAccounts([...previous, otherTab, incoming], incoming.userId);
    const { result } = mount();

    await expect(
      act(async () => {
        await result.current.finalize({
          previousToken: previous[0].token,
          previousAccounts: previous,
        });
      }),
    ).rejects.toBeInstanceOf(AddAccountCapError);

    expect(listStoredAccounts().map((a) => a.userId)).toEqual(
      previous.map((a) => a.userId),
    );
  });

  it("still surfaces the cap error when the session refresh fails", async () => {
    // Swallowing the rejection here would leave the user signed in as the
    // account we just rejected, with no error on screen.
    refreshUser.mockRejectedValue(new Error("network down"));
    const previous = full();
    const snap = afterLoginWith(previous, makeStoredAccount());
    const { result } = mount();

    await expect(
      act(async () => {
        await result.current.finalize(snap);
      }),
    ).rejects.toBeInstanceOf(AddAccountCapError);

    expect(listStoredAccounts()).toHaveLength(MAX_ACCOUNTS);
    expect(getAuthToken()).toBe(previous[0].token);
  });

  it("does nothing when the just-logged-in token is not in the stored list", async () => {
    // Defensive branch: `handleUserData` upserts, so this should not happen —
    // but throwing the cap error here would lock a legitimate login out.
    const previous = full();
    seedStoredAccounts(previous, previous[0].userId);
    localStorage.setItem("auth_token", "token-nobody-knows");
    const { result } = mount();

    await act(async () => {
      await result.current.finalize({
        previousToken: previous[0].token,
        previousAccounts: previous,
      });
    });

    expect(listStoredAccounts()).toHaveLength(MAX_ACCOUNTS);
  });

  it("snapshot() captures the list before the login mutates it", () => {
    const previous = [makeStoredAccount()];
    seedStoredAccounts(previous, previous[0].userId);
    const { result } = mount();

    const snap = result.current.snapshot();
    localStorage.setItem(
      STORED_ACCOUNTS_KEY,
      JSON.stringify([...previous, makeStoredAccount()]),
    );

    expect(snap.previousAccounts).toHaveLength(1);
    expect(snap.previousToken).toBe(previous[0].token);
  });
});

describe("finalizeGoogle", () => {
  it("no-ops loudly in dev when the caller forgot to snapshot on click", async () => {
    // Silently skipping the cap check would look like the cap does not exist.
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const previous = full();
    afterLoginWith(previous, makeStoredAccount());
    const { result } = mount();

    await act(async () => {
      await result.current.finalizeGoogle();
    });

    expect(warn).toHaveBeenCalledWith(expect.stringContaining("captureGoogleSnapshot"));
    expect(listStoredAccounts()).toHaveLength(MAX_ACCOUNTS + 1);
  });

  it("enforces the cap using the snapshot taken at click time", async () => {
    const previous = full();
    seedStoredAccounts(previous, previous[0].userId);
    const { result } = mount();

    act(() => result.current.captureGoogleSnapshot());
    // The popup returns and AuthContext has already stored the new account.
    const incoming = makeStoredAccount();
    seedStoredAccounts([...previous, incoming], incoming.userId);

    await expect(
      act(async () => {
        await result.current.finalizeGoogle();
      }),
    ).rejects.toBeInstanceOf(AddAccountCapError);
    expect(listStoredAccounts()).toHaveLength(MAX_ACCOUNTS);
  });

  it("clears the snapshot so a retry re-captures instead of reusing a stale one", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const previous = full();
    seedStoredAccounts(previous, previous[0].userId);
    const { result } = mount();

    act(() => result.current.captureGoogleSnapshot());
    const incoming = makeStoredAccount();
    seedStoredAccounts([...previous, incoming], incoming.userId);
    await expect(
      act(async () => {
        await result.current.finalizeGoogle();
      }),
    ).rejects.toBeInstanceOf(AddAccountCapError);

    // Second call with no fresh snapshot must warn, not silently re-apply.
    await act(async () => {
      await result.current.finalizeGoogle();
    });
    expect(warn).toHaveBeenCalledWith(expect.stringContaining("captureGoogleSnapshot"));
  });

  it("stays out of the way outside add-account mode", async () => {
    setSearchParams({});
    const previous = full();
    seedStoredAccounts(previous, previous[0].userId);
    const { result } = mount();

    act(() => result.current.captureGoogleSnapshot());
    const incoming = makeStoredAccount();
    seedStoredAccounts([...previous, incoming], incoming.userId);

    await act(async () => {
      await result.current.finalizeGoogle();
    });

    expect(listStoredAccounts()).toHaveLength(MAX_ACCOUNTS + 1);
  });
});

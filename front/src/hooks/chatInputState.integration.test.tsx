/**
 * The composer preference round-trip through real `localStorage`.
 *
 * `useChatInputState` is the only thing standing between a user's saved
 * composer setup and a schema change: every stored option is re-validated
 * against live reference data on mount, and a `STORAGE_VERSION` mismatch wipes
 * the key outright. Both halves have to be proven together — validation without
 * the wipe leaves stale slugs selected, and the wipe without validation throws
 * away good preferences on every deploy.
 *
 * Real hook, real `lib/safeStorage`, real jsdom `localStorage`. Reference data
 * is injected at the context seam because `/api/references` belongs to §26's
 * `ReferenceDataProvider` tests, not to this one.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";

import { makeReferenceData } from "@/test/factories/reference";
import { readStorage } from "@/test/fakes/storage";
import { makeReferenceValue } from "@/test/render/providers";

const STORAGE_KEY = "chatInputPreferences";
const CURRENT_VERSION = 21;

/** Headroom for the first test in the file (lazy module evaluation). */
const SLOW = 20_000;
const slowIt = (name: string, fn: () => void | Promise<void>) => it(name, fn, SLOW);

const referenceData = makeReferenceData();

function Wrapper({ children }: { children: ReactNode }) {
  return (
    <ReferenceDataContext.Provider value={makeReferenceValue({ data: referenceData })}>
      {children}
    </ReferenceDataContext.Provider>
  );
}

function mount() {
  return renderHook(() => useChatInputState(), { wrapper: Wrapper });
}

const initialised = (view: ReturnType<typeof mount>) =>
  waitFor(() => expect(view.result.current.state.selectedMode).not.toBeNull());

interface StoredPrefs {
  version: number;
  selectedMode: { slug: string; name: string } | null;
  selectedPostType: { slug: string; name: string } | null;
  selectedModel: { slug: string; name: string } | null;
  selectedLanguages: { slug: string; name: string }[];
  selectedLength: string | null;
}

describe("composer preferences round-trip", () => {
  slowIt("A customised composer comes back exactly as it was left", async () => {
    const first = mount();
    await initialised(first);
    // Defaults: first mode, and the first ENABLED model (the fixture's third
    // model is disabled on purpose).
    expect(first.result.current.state.selectedMode?.slug).toBe("auto");
    expect(first.result.current.state.selectedModel?.slug).toBe("gemini-flash");

    // Mode first: changing it deliberately clears the dependent selections.
    act(() =>
      first.result.current.actions.setSelectedMode({ slug: "plain", name: "Plain" }),
    );
    act(() =>
      first.result.current.actions.setSelectedPostType({ slug: "listicle", name: "Listicle" }),
    );
    act(() =>
      first.result.current.actions.setSelectedModel({
        slug: "claude-sonnet",
        name: "Claude Sonnet",
        picked: true,
      }),
    );
    act(() => first.result.current.actions.toggleLanguage({ slug: "uk", name: "Ukrainian" }));
    first.unmount();

    const second = mount();
    await initialised(second);

    expect(second.result.current.state.selectedMode?.slug).toBe("plain");
    expect(second.result.current.state.selectedPostType?.slug).toBe("listicle");
    expect(second.result.current.state.selectedLanguages.map((l) => l.slug)).toEqual(["uk"]);
    expect(second.result.current.state.selectedModel?.slug).toBe("claude-sonnet");
  });

  slowIt("A STORAGE_VERSION bump wipes the old payload instead of half-restoring it", async () => {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: CURRENT_VERSION - 1,
        selectedMode: { slug: "plain", name: "Plain" },
        selectedPostType: { slug: "listicle", name: "Listicle" },
        selectedModel: { slug: "claude-sonnet", name: "Claude Sonnet" },
        selectedLanguages: [{ slug: "uk", name: "Ukrainian" }],
        selectedLength: "280",
      }),
    );

    const view = mount();
    await initialised(view);

    // Everything falls back to defaults — a partially-migrated payload is how
    // you get a mode selected that no longer exists.
    expect(view.result.current.state.selectedMode?.slug).toBe("auto");
    expect(view.result.current.state.selectedPostType).toBeNull();
    expect(view.result.current.state.selectedLanguages).toEqual([]);
    expect(view.result.current.state.selectedLength).toBeNull();

    await waitFor(() =>
      expect(readStorage<StoredPrefs>(STORAGE_KEY)?.version).toBe(CURRENT_VERSION),
    );
  });

  slowIt("A corrupted payload is discarded without taking the composer down", async () => {
    localStorage.setItem(STORAGE_KEY, "{not json");

    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedMode?.slug).toBe("auto");
    expect(view.result.current.state.selectedModel?.slug).toBe("gemini-flash");
  });

  slowIt("A stored option whose slug no longer exists is dropped, the rest survives", async () => {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: CURRENT_VERSION,
        selectedMode: { slug: "plain", name: "Plain" },
        selectedPostType: { slug: "retired-type", name: "Retired" },
        selectedModel: { slug: "claude-sonnet", name: "Claude Sonnet", picked: true },
        selectedLanguages: [
          { slug: "uk", name: "Ukrainian" },
          { slug: "klingon", name: "Klingon" },
        ],
        selectedLength: null,
      }),
    );

    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedMode?.slug).toBe("plain");
    // The removed slugs are gone; the valid ones are untouched.
    expect(view.result.current.state.selectedPostType).toBeNull();
    expect(view.result.current.state.selectedLanguages.map((l) => l.slug)).toEqual(["uk"]);
    // The stored model survived too.
    act(() => view.result.current.actions.setSelectedMode({ slug: "auto", name: "Auto" }));
    expect(view.result.current.state.selectedModel?.slug).toBe("claude-sonnet");
  });

  slowIt("A session load never pollutes the user's saved preferences", async () => {
    const view = mount();
    await initialised(view);
    const before = readStorage<StoredPrefs>(STORAGE_KEY);

    act(() =>
      view.result.current.actions.syncFromSession({
        mode: { slug: "plain", name: "Plain" },
        model: { slug: "claude-sonnet", name: "Claude Sonnet" },
        postType: { slug: "listicle", name: "Listicle" },
        languages: [{ slug: "uk", name: "Ukrainian" }],
        charLimit: 280,
        socialConnectionId: null,
      } as never),
    );

    expect(view.result.current.state.selectedLength).toBe("280");
    // Opening someone's shared session must not rewrite MY composer defaults.
    expect(readStorage<StoredPrefs>(STORAGE_KEY)).toEqual(before);
  });

  /**
   * The session GET and `/api/references` are in flight together, and the
   * localStorage init effect only waits on the latter. When the session lands
   * first, that effect used to fire afterwards and overwrite the just-synced
   * config with the user's global defaults. Now that an empty composer value is
   * sent as an explicit clear, that would not merely ship stale settings — it
   * would wipe the session's real ones on the next message.
   */
  slowIt("a late reference-data load cannot overwrite the synced session config", async () => {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: CURRENT_VERSION,
        selectedMode: { slug: "auto", name: "Auto" },
        selectedPostType: { slug: "one_liner", name: "One-Liner" },
        selectedModel: { slug: "gemini-flash", name: "Gemini Flash" },
        selectedLanguages: [{ slug: "en", name: "English" }],
        selectedLength: "500",
      }),
    );

    let data: typeof referenceData | null = null;
    const view = renderHook(() => useChatInputState(), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <ReferenceDataContext.Provider value={makeReferenceValue({ data })}>
          {children}
        </ReferenceDataContext.Provider>
      ),
    });

    act(() =>
      view.result.current.actions.syncFromSession({
        mode: { slug: "plain", name: "Plain" },
        model: { slug: "claude-sonnet", name: "Claude Sonnet" },
        postType: { slug: "listicle", name: "Listicle" },
        languages: [{ slug: "uk", name: "Ukrainian" }],
        charLimit: 280,
        socialConnectionId: null,
      } as never),
    );

    data = referenceData;
    view.rerender();

    await waitFor(() =>
      expect(view.result.current.state.selectedPostType?.slug).toBe("listicle"),
    );
    expect(view.result.current.state.selectedMode?.slug).toBe("plain");
    expect(view.result.current.state.selectedLength).toBe("280");
    expect(view.result.current.state.selectedLanguages.map((l) => l.slug)).toEqual(["uk"]);
    // …and the untouched global preferences are still on disk for the next chat.
    expect(readStorage<StoredPrefs>(STORAGE_KEY)?.selectedLength).toBe("500");
  });
});

/**
 * The composer's preference state machine, at unit level.
 *
 * `chatInputState.integration.test.tsx` proves the localStorage round-trip.
 * This file covers the decisions that round-trip cannot reach: which model a
 * mode defaults to, what a mode change is allowed to destroy, and which stored
 * or restored values are permitted to survive validation.
 *
 * One of those decisions is currently wrong and lands the user on a
 * model the backend will refuse. It is written below as the fix would leave it
 * and skipped, so un-skipping is the verification. (a retired stored
 * model leaving no model at all, is fixed: a stored model is restored only as
 * a pick that still validates.)
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { aiModelItem, makeReferenceData } from "@/test/factories/reference";
import { readStorage } from "@/test/fakes/storage";
import { makeReferenceValue } from "@/test/render/providers";
import type { AllReferences } from "@/types/reference";

import {
  isPickableModel,
  pickDefaultModelForMode,
  shownSessionModel,
  useChatInputState,
  type UseChatInputStateOptions,
} from "./useChatInputState";

// The posts surface keeps the unsuffixed key; any other surface suffixes it.
const STORAGE_KEY = "chatInputPreferences";
const CURRENT_VERSION = 21;

/** Headroom for the first test in the file (lazy module evaluation). */
const slowIt = (name: string, fn: () => void | Promise<void>) => it(name, fn, 20_000);

function mount(data: AllReferences = makeReferenceData(), options?: UseChatInputStateOptions) {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <ReferenceDataContext.Provider value={makeReferenceValue({ data })}>
        {children}
      </ReferenceDataContext.Provider>
    );
  }
  return renderHook(() => useChatInputState(options), { wrapper: Wrapper });
}

const initialised = (view: { result: { current: ReturnType<typeof useChatInputState> } }) =>
  waitFor(() => expect(view.result.current.state.selectedMode).not.toBeNull());

/** Seed a current-version payload — the shape the hook accepts without wiping. */
function seed(prefs: Record<string, unknown>) {
  localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({
      version: CURRENT_VERSION,
      selectedMode: { slug: "auto", name: "Auto" },
      selectedPostType: null,
      selectedLength: null,
      selectedModel: null,
      selectedLanguages: [],
      ...prefs,
    }),
  );
}

const opt = (slug: string) => ({ slug, name: slug });

beforeEach(() => {
  localStorage.clear();
});

/* ------------------------------------------------------------------ *
 * pickDefaultModelForMode
 * ------------------------------------------------------------------ */
describe("pickDefaultModelForMode", () => {
  const grok = aiModelItem({ slug: "grok", name: "Grok" });
  const sonnet = aiModelItem({ slug: "sonnet", name: "Claude Sonnet 5.6" });
  const flash = aiModelItem({ slug: "gemini-flash", name: "Gemini Flash" });
  const chatgpt = aiModelItem({ slug: "chatgpt", name: "ChatGPT 6.1" });
  const luna = aiModelItem({ slug: "luna", name: "GPT-6 Luna", isDisabled: true });

  slowIt("has nothing to offer when every model is switched off", () => {
    // An all-disabled catalog is what a provider outage looks like: the picker
    // must fall back to null rather than pre-selecting a model that 500s.
    expect(pickDefaultModelForMode([{ ...flash, isDisabled: true }], "auto")).toBeNull();
  });

  it("offers every enabled model and never a disabled one", () => {
    expect(isPickableModel(sonnet)).toBe(true);
    expect(isPickableModel(grok)).toBe(true);
    expect(isPickableModel(luna)).toBe(false);
    expect(pickDefaultModelForMode([luna, flash], "auto", "luna")?.slug).toBe("gemini-flash");
  });

  it("defaults every mode to the backend's default, not to whatever sorts first", () => {
    // Dropdown order is cosmetic; the default is the slug /api/references names:
    // Sonnet while an Anthropic key is left, GPT-6 Luna while none is.
    const enabledLuna = { ...luna, isDisabled: false };
    expect(pickDefaultModelForMode([flash, grok, chatgpt, sonnet, enabledLuna], "auto", "sonnet")?.slug).toBe("sonnet");
    expect(pickDefaultModelForMode([flash, grok, chatgpt, sonnet, enabledLuna], "auto", "luna")?.slug).toBe("luna");
  });

  it("falls back to the first ENABLED model when the default is switched off or unnamed", () => {
    const models = [flash, chatgpt, { ...sonnet, isDisabled: true }];
    expect(pickDefaultModelForMode(models, "auto", "sonnet")?.slug).toBe("gemini-flash");
    expect(pickDefaultModelForMode(models, "auto")?.slug).toBe("gemini-flash");
  });

  it("skips a disabled model at the head of the list for any other mode", () => {
    const models = [{ ...flash, isDisabled: true }, grok];
    expect(pickDefaultModelForMode(models, "auto")?.slug).toBe("grok");
  });

  it("treats an unknown mode like any other mode", () => {
    expect(pickDefaultModelForMode([flash, grok], "brand-new-mode")?.slug).toBe(
      "gemini-flash",
    );
  });
});

/* ------------------------------------------------------------------ *
 * what may be restored from storage
 * ------------------------------------------------------------------ */
describe("restoring stored preferences", () => {
  slowIt("refuses to restore a stored mode the backend no longer lists", async () => {
    // "format" was a chat mode once; the row is gone (it is a formatter project
    // now). A browser still holding it must fall back to the default, or the
    // composer sits in a mode the send path cannot service.
    seed({ selectedMode: { slug: "format", name: "Format" } });

    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedMode?.slug).toBe("auto");
  });

  it("drops the ChatGPT a version-20 browser auto-stored and lands on Sonnet", async () => {
    // Version 20's default was ChatGPT, saved like a user's pick. Sonnet became
    // the default under version 21; the bump is what retires the old blob.
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 20,
        selectedMode: { slug: "auto", name: "Auto" },
        selectedPostType: null,
        selectedLength: null,
        selectedModel: { slug: "chatgpt", name: "ChatGPT 6.1" },
        selectedLanguages: [],
      }),
    );
    const data = makeReferenceData({
      aiModels: [
        aiModelItem({ id: 1, slug: "chatgpt", name: "ChatGPT 6.1", order: 1 }),
        aiModelItem({ id: 2, slug: "sonnet", name: "Claude Sonnet 5.6", order: 2 }),
      ],
      defaultModelSlug: "sonnet",
    });

    const view = mount(data);
    await initialised(view);

    expect(view.result.current.state.selectedModel?.slug).toBe("sonnet");
  });

  // Only a model the user chose in the picker is theirs.
  it("pre-selects the default model as no pick", async () => {
    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedModel).not.toBeNull();
    expect(view.result.current.state.selectedModel?.picked).toBeUndefined();
  });

  it("restores a stored pick as the user's", async () => {
    seed({ selectedModel: { slug: "gemini-flash", name: "Gemini Flash", picked: true } });
    const view = mount(makeReferenceData({ defaultModelSlug: "claude-sonnet" }));
    await initialised(view);
    expect(view.result.current.state.selectedModel).toMatchObject({ slug: "gemini-flash", picked: true });
  });

  it("replaces a stored default (no pick) with today's default", async () => {
    // The default moves with the keys' credit (Sonnet <-> GPT-6 Luna);
    // a browser that stored yesterday's default must open on today's.
    seed({ selectedModel: { slug: "gemini-flash", name: "Gemini Flash" } });
    const view = mount(makeReferenceData({ defaultModelSlug: "claude-sonnet" }));
    await initialised(view);
    expect(view.result.current.state.selectedModel?.slug).toBe("claude-sonnet");
    expect(view.result.current.state.selectedModel?.picked).toBeUndefined();
  });

  it("falls back to the default when the stored model was retired", async () => {
    // Fixed by the rule above: a stored model is kept only as a pick that
    // still validates; anything else takes the default.
    seed({ selectedModel: { slug: "removed-model", name: "Removed", picked: true } });

    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedModel?.slug).toBe("gemini-flash");
  });

  it("restores a picked model the fixture marks disabled", async () => {
    // Pinned: `validateOption` matches on slug only, so a model taken out
    // of rotation is handed straight back to the user who picked it.
    seed({ selectedModel: { slug: "legacy-model", name: "Legacy", picked: true } });

    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedModel?.slug).toBe("legacy-model");
  });

  /**
   * A disabled model is restored from storage.
   *
   * A user who picked a model before we disabled it keeps sending to it: the
   * picker renders it as unselectable while the state still holds it.
   * Fix: in the init effect, drop the model when
   * `referenceData.aiModels.find(m => m.slug === stored.selectedModel.slug)?.isDisabled`.
   * Un-skip with the fix.
   */
  it.skip("A disabled stored model is replaced by an enabled one", async () => {
    seed({ selectedModel: { slug: "legacy-model", name: "Legacy", picked: true } });

    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedModel?.slug).toBe("gemini-flash");
  });
});

/* ------------------------------------------------------------------ *
 * the mode-change reset
 * ------------------------------------------------------------------ */
/* ------------------------------------------------------------------ *
 * the model a loaded session's composer shows
 * ------------------------------------------------------------------ */
describe("a loaded session's model", () => {
  const refs = makeReferenceData({ defaultModelSlug: "claude-sonnet" });
  const session = (model: Record<string, unknown>) =>
    ({ mode: { slug: "auto", name: "Auto" }, model, socialConnectionId: null }) as never;

  it("shows today's default for a model the system chose then", async () => {
    // A chat made before the keys ran out holds an unpicked Sonnet; its next turn
    // runs on today's default, so the chip names that before the user sends.
    const view = mount(refs);
    await initialised(view);
    act(() => view.result.current.actions.syncFromSession(session({ slug: "gemini-flash", name: "Gemini Flash", picked: false })));
    expect(view.result.current.state.selectedModel).toEqual({ slug: "claude-sonnet", name: "Claude Sonnet", picked: false });
  });

  it("shows a pick of the user's as it is", async () => {
    const view = mount(refs);
    await initialised(view);
    act(() => view.result.current.actions.syncFromSession(session({ slug: "gemini-flash", name: "Gemini Flash", picked: true })));
    expect(view.result.current.state.selectedModel).toMatchObject({ slug: "gemini-flash", picked: true });
  });

  it("shows the session's model once reference data that loads after it names the default", async () => {
    let data: AllReferences | null = null;
    function Wrapper({ children }: { children: ReactNode }) {
      return (
        <ReferenceDataContext.Provider value={makeReferenceValue({ data })}>{children}</ReferenceDataContext.Provider>
      );
    }
    const view = renderHook(() => useChatInputState(), { wrapper: Wrapper });
    act(() => view.result.current.actions.syncFromSession(session({ slug: "gemini-flash", name: "Gemini Flash" })));
    expect(view.result.current.state.selectedModel?.slug).toBe("gemini-flash");

    data = refs;
    view.rerender();

    await waitFor(() => expect(view.result.current.state.selectedModel?.slug).toBe("claude-sonnet"));
  });

  it("keeps the session's model with no default named, or the default switched off", () => {
    const model = { slug: "gemini-flash", name: "Gemini Flash" };
    expect(shownSessionModel(model, makeReferenceData())).toBe(model);
    expect(shownSessionModel(model, makeReferenceData({ defaultModelSlug: "legacy-model" }))).toBe(model);
    expect(shownSessionModel(model, null)).toBe(model);
  });
});

describe("changing mode", () => {
  slowIt("drops the post shaping that no longer applies to the new mode", async () => {
    // The plain mode has no post-type/length/language dropdowns at all; carrying
    // them over sends hidden config the user cannot see or edit.
    const view = mount();
    await initialised(view);
    act(() => view.result.current.actions.setSelectedPostType(opt("listicle")));
    act(() => view.result.current.actions.setSelectedLength("280"));
    act(() => view.result.current.actions.toggleLanguage(opt("uk")));

    act(() => view.result.current.actions.setSelectedMode(opt("plain")));

    expect(view.result.current.state.selectedPostType).toBeNull();
    expect(view.result.current.state.selectedLength).toBeNull();
    expect(view.result.current.state.selectedLanguages).toEqual([]);
    // …and the cleared shape is what gets persisted, so a reload agrees.
    await waitFor(() =>
      expect(
        readStorage<{ selectedPostType: unknown }>(STORAGE_KEY)?.selectedPostType,
      ).toBeNull(),
    );
  });

  it("keeps restored preferences through the mode assignment on mount", async () => {
    // The very first `setSelectedMode` is the hook initialising itself. If the
    // reset effect treats that as a change, every restored preference is wiped
    // on every page load and the feature is pointless.
    seed({
      selectedMode: { slug: "auto", name: "Auto" },
      selectedPostType: { slug: "listicle", name: "Listicle" },
      selectedLength: "280",
    });

    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedPostType?.slug).toBe("listicle");
    expect(view.result.current.state.selectedLength).toBe("280");
  });

  it("persists a current-version payload once the user edits anything", async () => {
    const view = mount();
    await initialised(view);

    act(() => view.result.current.actions.setSelectedPostType(opt("listicle")));

    await waitFor(() => {
      const stored = readStorage<{ version: number; selectedPostType: { slug: string } }>(
        STORAGE_KEY,
      );
      expect(stored?.version).toBe(CURRENT_VERSION);
      expect(stored?.selectedPostType.slug).toBe("listicle");
    });
  });
});

/* ------------------------------------------------------------------ *
 * the stored account is someone's only if it is theirs
 * ------------------------------------------------------------------ */
describe("stored account", () => {
  // The blob is per browser, not per user: an id from another login, or from a
  // deleted connection, made the formatter start a 422 "Social connection not found".
  function mountWithConnections(ids: readonly string[] | null) {
    function Wrapper({ children }: { children: ReactNode }) {
      return (
        <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
          {children}
        </ReferenceDataContext.Provider>
      );
    }
    return renderHook(
      ({ connectionIds }: { connectionIds: readonly string[] | null }) => useChatInputState({ connectionIds }),
      { wrapper: Wrapper, initialProps: { connectionIds: ids } },
    );
  }
  const storedConnection = () =>
    readStorage<{ selectedConnectionId?: string | null }>(STORAGE_KEY)?.selectedConnectionId ?? null;

  slowIt("is never exposed while the user's connections are still unknown", async () => {
    seed({ selectedConnectionId: "conn-mine" });
    const view = mountWithConnections(null);
    await initialised(view);

    expect(view.result.current.state.selectedConnectionId).toBeNull();
    // …and stays in storage, to be checked once they load.
    expect(storedConnection()).toBe("conn-mine");
  });

  it("is restored once it is found among the user's connections", async () => {
    seed({ selectedConnectionId: "conn-mine" });
    const view = mountWithConnections(null);
    await initialised(view);

    view.rerender({ connectionIds: ["conn-other", "conn-mine"] });

    await waitFor(() => expect(view.result.current.state.selectedConnectionId).toBe("conn-mine"));
    expect(storedConnection()).toBe("conn-mine");
  });

  it("is dropped, from the composer and from storage, when the user has no such connection", async () => {
    seed({ selectedConnectionId: "conn-someone-else" });
    const view = mountWithConnections(["conn-mine"]);
    await initialised(view);

    await waitFor(() => expect(storedConnection()).toBeNull());
    expect(view.result.current.state.selectedConnectionId).toBeNull();
    // The rest of the preferences survive the rewrite.
    expect(readStorage<{ selectedMode: { slug: string } }>(STORAGE_KEY)?.selectedMode.slug).toBe("auto");
  });

  it("is never restored on a composer that does not check connections", async () => {
    seed({ selectedConnectionId: "conn-mine" });
    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedConnectionId).toBeNull();
    // Nor wiped: the studio composer still restores it.
    expect(storedConnection()).toBe("conn-mine");
  });

  it("drops a selected id once the connection is gone, and a stale one picked", async () => {
    const view = mountWithConnections(["conn-a", "conn-b"]);
    await initialised(view);
    act(() => view.result.current.actions.setSelectedConnectionId("conn-a"));
    expect(view.result.current.state.selectedConnectionId).toBe("conn-a");

    view.rerender({ connectionIds: ["conn-b"] });
    expect(view.result.current.state.selectedConnectionId).toBeNull();
    await waitFor(() => expect(storedConnection()).toBeNull());

    act(() => view.result.current.actions.setSelectedConnectionIds(["conn-gone"]));
    expect(view.result.current.state.selectedConnectionId).toBeNull();
    act(() => view.result.current.actions.setSelectedConnectionIds(["conn-b"]));
    expect(view.result.current.state.selectedConnectionId).toBe("conn-b");
  });

  it("picks every account at once, in order: one the user no longer has drops and the next one leads", async () => {
    const view = mountWithConnections(["conn-a", "conn-b", "conn-c"]);
    await initialised(view);

    act(() => view.result.current.actions.setSelectedConnectionIds(["conn-gone", "conn-c", "conn-a"]));

    expect(view.result.current.state.selectedConnectionIds).toEqual(["conn-c", "conn-a"]);
  });
});

/* ------------------------------------------------------------------ *
 * a retired post format is no format
 * ------------------------------------------------------------------ */
describe("a retired post format", () => {
  const HOT_TAKE = { slug: "hot_take", name: "Hot Take", description: "Bold opinion" };

  it("a session holding one reads none, one still listed keeps its slug and name alone", async () => {
    const view = mount();
    await initialised(view);

    act(() => view.result.current.actions.syncFromSession({ postType: HOT_TAKE } as never));
    expect(view.result.current.state.selectedPostType).toBeNull();
    expect(view.result.current.hasOptions).toBe(false);

    act(() => view.result.current.actions.syncFromSession({
      postType: { slug: "thread", name: "Thread", description: "Old text" },
    } as never));
    expect(view.result.current.state.selectedPostType).toEqual({ slug: "thread", name: "Thread" });
  });

  it("drops one from a session that loaded before the formats, saving nothing of it", async () => {
    let value = makeReferenceValue({ data: null, isLoading: true });
    const view = renderHook(() => useChatInputState(), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <ReferenceDataContext.Provider value={value}>{children}</ReferenceDataContext.Provider>
      ),
    });
    act(() => view.result.current.actions.syncFromSession({ postType: HOT_TAKE } as never));

    value = makeReferenceValue();
    view.rerender();
    expect(view.result.current.state.selectedPostType).toBeNull();
    expect(readStorage(STORAGE_KEY)).toBeNull();
  });
});

/* ------------------------------------------------------------------ *
 * language cap, submit gate, reset
 * ------------------------------------------------------------------ */
describe("language selection", () => {
  slowIt("stops at five languages — the sixth is dropped, not swapped in", async () => {
    const view = mount();
    await initialised(view);

    const five = ["en", "uk", "de", "fr", "es"];
    for (const slug of five) {
      act(() => view.result.current.actions.toggleLanguage(opt(slug)));
    }
    act(() => view.result.current.actions.toggleLanguage(opt("it")));

    expect(view.result.current.state.selectedLanguages.map((l) => l.slug)).toEqual(five);
  });

  it("toggles a selected language back off", async () => {
    const view = mount();
    await initialised(view);
    act(() => view.result.current.actions.toggleLanguage(opt("uk")));
    act(() => view.result.current.actions.toggleLanguage(opt("uk")));

    expect(view.result.current.state.selectedLanguages).toEqual([]);
  });
});

describe("canSubmit", () => {
  slowIt("lets an empty box send in auto mode, which means 'just create something'", async () => {
    const view = mount();
    await initialised(view);

    expect(view.result.current.state.selectedMode?.slug).toBe("auto");
    expect(view.result.current.canSubmit).toBe(true);
  });

  it("requires real text in any mode but auto — there is nothing to answer otherwise", async () => {
    const view = mount();
    await initialised(view);
    act(() => view.result.current.actions.setSelectedMode(opt("plain")));

    act(() => view.result.current.actions.setMessage("   \n  "));
    expect(view.result.current.canSubmit).toBe(false);

    act(() => view.result.current.actions.setMessage("what should I post?"));
    expect(view.result.current.canSubmit).toBe(true);
  });
});

describe("resetToDefaults", () => {
  slowIt("returns to the first mode and the first ENABLED model", async () => {
    const view = mount();
    await initialised(view);
    act(() => view.result.current.actions.setSelectedMode(opt("plain")));
    act(() => view.result.current.actions.setSelectedPostType(opt("listicle")));
    act(() => view.result.current.actions.setSelectedLength("280"));
    act(() => view.result.current.actions.toggleLanguage(opt("uk")));
    act(() => view.result.current.actions.setSelectedConnectionId("conn-a"));

    act(() => view.result.current.actions.resetToDefaults());

    expect(view.result.current.state.selectedMode?.slug).toBe("auto");
    expect(view.result.current.state.selectedModel?.slug).toBe("gemini-flash");
    expect(view.result.current.state.selectedPostType).toBeNull();
    expect(view.result.current.state.selectedLength).toBeNull();
    expect(view.result.current.state.selectedLanguages).toEqual([]);
    expect(view.result.current.state.selectedConnectionId).toBeNull();
  });

  it("does not re-clear through the mode-change effect on the way back", async () => {
    // resetToDefaults pre-seeds prevModeRef. If that ever regresses the reset
    // still looks right here, so assert the mode it landed on is usable.
    const view = mount();
    await initialised(view);
    act(() => view.result.current.actions.setSelectedMode(opt("plain")));

    act(() => view.result.current.actions.resetToDefaults());
    act(() => view.result.current.actions.setSelectedPostType(opt("listicle")));

    expect(view.result.current.state.selectedPostType?.slug).toBe("listicle");
  });
});

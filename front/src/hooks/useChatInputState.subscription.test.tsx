/**
 * The composer's model while Postory runs locally on a Claude or Codex subscription:
 * a chat or a stored pick holding a subscription model keeps it
 * whatever its state; one whose section is not ready cannot be newly picked; the API
 * models stay pickable; the default is the backend's.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { makeSubscriptionReferenceData } from "@/test/factories/reference";
import { makeReferenceValue } from "@/test/render/providers";
import type { AllReferences } from "@/types/reference";

import { pickDefaultModelForMode, shownSessionModel, useChatInputState } from "./useChatInputState";

const STORAGE_KEY = "chatInputPreferences";
const CURRENT_VERSION = 21;

function mount(data: AllReferences) {
  function Wrapper({ children }: { children: ReactNode }) {
    return <ReferenceDataContext.Provider value={makeReferenceValue({ data })}>{children}</ReferenceDataContext.Provider>;
  }
  return renderHook(() => useChatInputState(), { wrapper: Wrapper });
}
const initialised = (view: ReturnType<typeof mount>) =>
  waitFor(() => expect(view.result.current.state.selectedMode).not.toBeNull());
const session = (model: Record<string, unknown>) =>
  ({ mode: { slug: "auto", name: "Auto" }, model, socialConnectionId: null }) as never;

const claude = { slug: "claude-subscription", name: "Claude Opus 5.6 (subscription)" };
const codex = { slug: "codex-subscription", name: "ChatGPT 6.2 Sol (subscription)" };

beforeEach(() => localStorage.clear());

describe("the default", () => {
  it("keeps an API default even when an older catalogue names a ready subscription", () => {
    expect(pickDefaultModelForMode(makeSubscriptionReferenceData({ claude: "ready" }).aiModels, null, "claude-subscription"))
      .toEqual({ slug: "gemini-flash", name: "Gemini Flash" });
    const down = makeSubscriptionReferenceData({ claude: "logged_out", codex: "logged_out" });
    expect(pickDefaultModelForMode(down.aiModels, null, down.defaultModelSlug)).toEqual({ slug: "claude-sonnet", name: "Claude Sonnet" });
  });

  it("never lands on an unready subscription, even when named", () => {
    const refs = makeSubscriptionReferenceData({ claude: "limited" });
    expect(pickDefaultModelForMode(refs.aiModels, null, "claude-subscription")?.slug).toBe("gemini-flash");
  });

  it("a new composer opens on it", async () => {
    const view = mount(makeSubscriptionReferenceData({ claude: "ready" }));
    await initialised(view);
    expect(view.result.current.state.selectedModel).toEqual({ slug: "claude-sonnet", name: "Claude Sonnet" });
  });
});

describe("a chat holding a subscription model", () => {
  it("keeps it unpicked, whatever its state, and never shows today's default instead", () => {
    const refs = makeSubscriptionReferenceData({ claude: "ready", codex: "logged_out" });
    const held = { ...codex, picked: false };
    expect(shownSessionModel(held, refs)).toBe(held);
    // The section is down and the default moved to an API model: still the chat's own.
    const down = makeSubscriptionReferenceData({ claude: "logged_out", codex: "logged_out" });
    const onClaude = { ...claude, picked: false };
    expect(down.defaultModelSlug).toBe("claude-sonnet");
    expect(shownSessionModel(onClaude, down)).toBe(onClaude);
  });

  it("an unpicked API model still shows today's default", () => {
    const refs = makeSubscriptionReferenceData({ claude: "ready" });
    expect(shownSessionModel({ slug: "gemini-flash", name: "Gemini Flash", picked: false }, refs))
      .toEqual({ slug: "claude-sonnet", name: "Claude Sonnet", picked: false });
  });

  it("syncs from the session as it is", async () => {
    const view = mount(makeSubscriptionReferenceData({ claude: "unavailable", codex: "logged_out" }));
    await initialised(view);
    act(() => view.result.current.actions.syncFromSession(session({ ...claude, picked: false })));
    expect(view.result.current.state.selectedModel).toEqual({ ...claude, picked: false });
  });
});

describe("a new pick", () => {
  it("of an unready subscription is refused; the API models and a ready one stay pickable", async () => {
    const view = mount(makeSubscriptionReferenceData({ claude: "ready", codex: "logged_out" }));
    await initialised(view);

    act(() => view.result.current.actions.setSelectedModel({ ...codex, picked: true }));
    expect(view.result.current.state.selectedModel).toEqual({ slug: "claude-sonnet", name: "Claude Sonnet" });

    act(() => view.result.current.actions.setSelectedModel({ slug: "gemini-flash", name: "Gemini Flash", picked: true }));
    expect(view.result.current.state.selectedModel).toEqual({ slug: "gemini-flash", name: "Gemini Flash", picked: true });

    act(() => view.result.current.actions.setSelectedModel({ ...claude, picked: true }));
    expect(view.result.current.state.selectedModel).toEqual({ ...claude, picked: true });
  });

  it("the system's own set of an unready one (a followed turn) still passes", async () => {
    const view = mount(makeSubscriptionReferenceData({ claude: "ready", codex: "logged_out" }));
    await initialised(view);
    act(() => view.result.current.actions.setSelectedModel(codex));
    expect(view.result.current.state.selectedModel).toEqual(codex);
  });
});

describe("a stored pick", () => {
  it("a stored pick of an unready subscription is restored", async () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      version: CURRENT_VERSION,
      selectedMode: { slug: "auto", name: "Auto" },
      selectedPostType: null,
      selectedLength: null,
      selectedModel: { ...codex, picked: true },
      selectedLanguages: [],
    }));
    const view = mount(makeSubscriptionReferenceData({ claude: "ready", codex: "logged_out" }));
    await initialised(view);
    expect(view.result.current.state.selectedModel).toMatchObject({ ...codex, picked: true });
  });
});


describe("held choices without the optional catalogue", () => {
  it("keeps a subscription session rather than moving to API", () => {
    const refs = makeSubscriptionReferenceData();
    const apiOnly = { ...refs, aiModels: refs.aiModels.filter(m => !m.section), modelSections: [] };
    expect(shownSessionModel({ ...codex, picked: false }, apiOnly)).toEqual({ ...codex, picked: false });
  });
  it("restores a stored explicit choice even when the provider is off", async () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ version: CURRENT_VERSION,
      selectedMode: { slug: "auto", name: "Auto" }, selectedModel: { ...claude, picked: true }, selectedLanguages: [] }));
    const refs = makeSubscriptionReferenceData();
    const view = mount({ ...refs, aiModels: refs.aiModels.filter(m => !m.section), modelSections: [] });
    await initialised(view);
    expect(view.result.current.state.selectedModel).toEqual({ ...claude, picked: true });
  });
});

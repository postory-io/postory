/**
 * A model menu's groups and labels while Postory runs locally on a subscription,
 * and that with no sections a menu is exactly its own list.
 */
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { makeReferenceData, makeSubscriptionReferenceData } from "@/test/factories/reference";
import { makeReferenceValue } from "@/test/render/providers";
import type { AllReferences } from "@/types/reference";

import { isPickableModel } from "./useChatInputState";
import { isSubscriptionModel, isUnreadySubscriptionModel, modelMenuGroups, subscriptionModelLabel, useModelMenu } from "./useModelMenu";

describe("modelMenuGroups", () => {
  it("leaves a menu's own list as it is with no sections", () => {
    const refs = makeReferenceData();
    const listed = refs.aiModels.filter(isPickableModel);
    expect(modelMenuGroups(listed, refs)).toStrictEqual({ models: listed, sections: [] });
    expect(modelMenuGroups(listed, { ...refs, modelSections: [] })).toStrictEqual({ models: listed, sections: [] });
    expect(modelMenuGroups(listed, null)).toStrictEqual({ models: listed, sections: [] });
  });

  it("lists the API models, then each section with its model, state and message", () => {
    const refs = makeSubscriptionReferenceData({ claude: "ready", codex: "logged_out" });
    const listed = refs.aiModels.filter(isPickableModel);

    const groups = modelMenuGroups(listed, refs);

    expect(groups.models.map((m) => m.slug)).toEqual(["gemini-flash", "claude-sonnet"]);
    expect(groups.sections.map((s) => [s.key, s.title, s.state, s.ready, s.pickable, s.models.map((m) => m.slug)])).toEqual([
      ["claude", "Claude subscription", "ready", true, true, ["claude-subscription", "claude-subscription-sonnet"]],
      ["codex", "Codex subscription", "logged_out", false, false, ["codex-subscription", "codex-subscription-astra"]],
    ]);
    expect(groups.sections[1]).toMatchObject({
      message: "Not logged in.",
      resetsAt: null,
    });
  });

  it("gives a limited section its reset time, unpickable", () => {
    const refs = makeSubscriptionReferenceData({ claude: "limited" });
    const [claude] = modelMenuGroups(refs.aiModels.filter(isPickableModel), refs).sections;
    expect(claude).toMatchObject({ state: "limited", ready: false, pickable: false, resetsAt: "2026-12-03T10:00:00Z" });
  });

  it("works over the composer pill's own options (slug, name, short)", () => {
    const refs = makeSubscriptionReferenceData({ claude: "ready" });
    const options = refs.aiModels.filter(isPickableModel).map((m) => ({ slug: m.slug, name: m.name, short: m.name }));
    expect(modelMenuGroups(options, refs).models.map((m) => m.slug)).toEqual(["gemini-flash", "claude-sonnet"]);
  });
});

describe("subscription model label and readiness", () => {
  const refs = makeSubscriptionReferenceData({ claude: "ready", codex: "unavailable" });

  it("labels a subscription model with its section and state", () => {
    expect(subscriptionModelLabel("claude-subscription-sonnet", refs)).toStrictEqual({
      slug: "claude-subscription-sonnet", name: "Claude Sonnet 5.6 (subscription)", menuName: "Claude Sonnet 5.6",
      sectionKey: "claude", sectionTitle: "Claude subscription", state: "ready", ready: true,
    });
    expect(subscriptionModelLabel("codex-subscription", refs)).toMatchObject({ state: "unavailable", ready: false });
    expect(subscriptionModelLabel("codex-subscription-astra", refs)).toMatchObject({ sectionKey: "codex", ready: false });
  });

  it("gives an API model, an unknown slug and a catalogue with no sections no label", () => {
    expect(subscriptionModelLabel("claude-sonnet", refs)).toBeNull();
    expect(subscriptionModelLabel("nope", refs)).toBeNull();
    expect(subscriptionModelLabel(null, refs)).toBeNull();
    expect(subscriptionModelLabel("claude-subscription", { ...refs, modelSections: undefined })).toBeNull();
  });

  it("names only a subscription model whose section is not ready", () => {
    expect(isUnreadySubscriptionModel("codex-subscription", refs)).toBe(true);
    expect(isUnreadySubscriptionModel("claude-subscription", refs)).toBe(false);
    expect(isUnreadySubscriptionModel("claude-sonnet", refs)).toBe(false);
    expect(isUnreadySubscriptionModel("legacy-model", makeReferenceData())).toBe(false);
  });

  it("isPickableModel: an unready subscription is not, a ready one and the API models stay as they were", () => {
    expect(refs.aiModels.filter(isPickableModel).map((m) => m.slug)).toEqual(["gemini-flash", "claude-sonnet", "claude-subscription", "claude-subscription-sonnet"]);
    expect(makeReferenceData().aiModels.filter(isPickableModel).map((m) => m.slug)).toEqual(["gemini-flash", "claude-sonnet"]);
  });
});

describe("useModelMenu", () => {
  function mount(data: AllReferences | null, reloadQuietly = vi.fn(async () => {})) {
    const value = makeReferenceValue({ data, reloadQuietly });
    function Wrapper({ children }: { children: ReactNode }) {
      return <ReferenceDataContext.Provider value={value}>{children}</ReferenceDataContext.Provider>;
    }
    const models = (data ?? makeReferenceData()).aiModels.filter(isPickableModel);
    return { view: renderHook(() => useModelMenu(models), { wrapper: Wrapper }), reloadQuietly };
  }

  it("re-reads the state quietly when its menu opens, only while there are sections", () => {
    const { view, reloadQuietly } = mount(makeSubscriptionReferenceData());
    act(() => view.result.current.onOpenChange(false));
    expect(reloadQuietly).not.toHaveBeenCalled();
    act(() => view.result.current.onOpenChange(true));
    expect(reloadQuietly).toHaveBeenCalledTimes(1);
    expect(view.result.current.labelFor("claude-subscription")?.sectionTitle).toBe("Claude subscription");
  });

  it("with no sections opens with no read and lists the menu's models as they are", () => {
    const { view, reloadQuietly } = mount(makeReferenceData());
    act(() => view.result.current.onOpenChange(true));
    expect(reloadQuietly).not.toHaveBeenCalled();
    expect(view.result.current.sections).toEqual([]);
    expect(view.result.current.models.map((m) => m.slug)).toEqual(["gemini-flash", "claude-sonnet"]);
  });

  it("works outside a ReferenceDataProvider: no sections", () => {
    const models = makeReferenceData().aiModels;
    const view = renderHook(() => useModelMenu(models));
    expect(view.result.current.sections).toEqual([]);
    expect(view.result.current.models).toEqual(models);
    act(() => view.result.current.onOpenChange(true));
  });
});

describe("isSubscriptionModel", () => {
  it("knows a stored subscription choice with no catalogue, any provider's, and never an API model", () => {
    for (const slug of ["claude-subscription", "claude-subscription-sonnet", "codex-subscription", "codex-subscription-astra", "grok-subscription"]) {
      expect(isSubscriptionModel(slug)).toBe(true);
    }
    for (const slug of ["claude-sonnet", "gemini-flash", "chatgpt", "x-ai/grok-imagine-image-2.0", "", null, undefined]) {
      expect(isSubscriptionModel(slug)).toBe(false);
    }
  });
  it("takes a section's row in the live catalogue as a subscription model", () => {
    const refs = makeSubscriptionReferenceData({ claude: "ready" });
    const odd = { ...refs, aiModels: [...refs.aiModels, { ...refs.aiModels[0], slug: "local-writer", section: "claude" }] };
    expect(isSubscriptionModel("local-writer", odd)).toBe(true);
    expect(isSubscriptionModel("local-writer", refs)).toBe(false);
  });
});

/**
 * A model chosen in the model pill is the user's pick —
 * the composer's pre-selected default is not — so the choice carries `picked: true`.
 */
import { describe, expect, it, vi } from "vitest";

import { act } from "@testing-library/react";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { makeConnector } from "@/test/factories/connectors";
import { networksCatalog, networksCatalogWithout } from "@/test/factories/networks";
import { aiModelItem, makeReferenceData, makeSubscriptionReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen, userEvent } from "@/test/render";
import type { ChatInputStateResult } from "@/hooks/useChatInputState";

import { formatRowValue, StudioFormatRow, useFormatChoices } from "./StudioFormatRow";

describe("StudioFormatRow", () => {
  it("hands a model chosen in the pill to the composer as the user's pick", async () => {
    const setSelectedModel = vi.fn();
    const referenceData = makeReferenceData({
      aiModels: [
        aiModelItem({ id: 1, slug: "sonnet", name: "Claude Sonnet 5.6", order: 1 }),
        aiModelItem({ id: 2, slug: "chatgpt", name: "ChatGPT 6.1", order: 2 }),
      ],
    });
    const state = {
      selectedPostType: null, selectedLength: null, selectedLanguages: [],
      selectedModel: { slug: "sonnet", name: "Claude Sonnet 5.6" }, selectedConnectionIds: [],
    } as unknown as ChatInputStateResult["state"];
    const actions = { setSelectedModel } as unknown as ChatInputStateResult["actions"];

    renderWithProviders(<StudioFormatRow state={state} actions={actions} referenceData={referenceData} />);
    await userEvent.click(screen.getByTestId("composer-model-pill"));
    await userEvent.click(screen.getByRole("radio", { name: "ChatGPT 6.1" }));

    expect(setSelectedModel).toHaveBeenCalledWith({ slug: "chatgpt", name: "ChatGPT 6.1", picked: true });
  });

  it("lists no account on a network closed to the user (a demoted reviewer's Instagram) — S7-T5", async () => {
    // The catalog lists Instagram and Facebook.
    setNetworksCatalog(networksCatalog());
    const state = {
      selectedPostType: null, selectedLength: null, selectedLanguages: [], selectedModel: null, selectedConnectionIds: [],
    } as unknown as ChatInputStateResult["state"];
    const actions = {} as unknown as ChatInputStateResult["actions"];
    const connectors = [
      makeConnector({ id: "x1", platform: "x", platform_username: "acme" }),
      makeConnector({ id: "ig1", platform: "instagram", platform_username: "qa.ig" }),
      makeConnector({ id: "fb1", platform: "facebook", platform_username: "qa.page" }),
    ];
    renderWithProviders(
      <StudioFormatRow state={state} actions={actions} referenceData={makeReferenceData()} connectors={connectors} />,
    );
    await userEvent.click(screen.getByTestId("composer-account-stack"));
    expect(screen.getAllByRole("checkbox")).toHaveLength(3);

    // Demoted: the catalog no longer lists them, and the open picker follows it.
    act(() => setNetworksCatalog(networksCatalogWithout("instagram", "facebook")));
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
    expect(screen.queryByText("@qa.ig")).not.toBeInTheDocument();
  });

  it("shows a held subscription model whose section is not ready, and offers it to no new pick", async () => {
    const state = {
      selectedPostType: null, selectedLength: null, selectedLanguages: [],
      selectedModel: { slug: "codex-subscription-astra", name: "ChatGPT 6.3 Astra (subscription)" }, selectedConnectionIds: [],
    } as unknown as ChatInputStateResult["state"];
    const actions = { setSelectedModel: vi.fn() } as unknown as ChatInputStateResult["actions"];

    renderWithProviders(
      <StudioFormatRow state={state} actions={actions} referenceData={makeSubscriptionReferenceData({ claude: "ready", codex: "logged_out" })} />,
    );

    expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName("Model: ChatGPT 6.3 Astra (subscription)");
    await userEvent.click(screen.getByTestId("composer-model-pill"));
    expect(screen.getByRole("radio", { name: "Claude Sonnet 5.6 (subscription)" })).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "ChatGPT 6.3 Astra (subscription)" })).not.toBeInTheDocument();
  });

  it("with no sections its choices hold no subscription key at all", () => {
    const seen: { choices?: ReturnType<typeof useFormatChoices> } = {};
    function Probe() {
      seen.choices = useFormatChoices(makeReferenceData());
      return null;
    }
    renderWithProviders(<Probe />);
    const choices = seen.choices!;
    expect(choices).not.toHaveProperty("heldModels");
    const { choices: valued, value } = formatRowValue(choices, {
      selectedPostType: null, selectedLength: null, selectedLanguages: [], selectedModel: { slug: "claude-sonnet", name: "Claude Sonnet" },
    });
    expect(valued).toBe(choices);
    expect(value.model).toEqual({ slug: "claude-sonnet", name: "Claude Sonnet", short: "Sonnet" });
  });
});

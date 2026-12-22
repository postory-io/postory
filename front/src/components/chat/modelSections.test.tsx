/** The local subscription sections as the model menus show them (two rows a subscription). */
import { within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { START_COMMAND } from "@/edition/localAi";
import { IsMobileOverrideProvider } from "@/hooks/useIsMobile";
import { isPickableModel } from "@/hooks/useChatInputState";
import { closeSubscriptionLogin, useSubscriptionLoginTarget } from "@/lib/subscriptionLogin";
import { makeSubscriptionReferenceData } from "@/test/factories/reference";
import { screen, userEvent } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { ModelPill } from "./composer/ModelPill";
import { ModelDropdown } from "./dropdowns/ModelDropdown";

const desktop = [({ children }: { children: React.ReactNode }) => <IsMobileOverrideProvider value={false}>{children}</IsMobileOverrideProvider>];

describe("model menu subscription sections", () => {
  it("the composer pill: each writer's row under its header, named without it; a logged-out one is off and offers to log in", async () => {
    const refs = makeSubscriptionReferenceData({ claude: "ready", codex: "logged_out" });
    const reloadQuietly = vi.fn(async () => {});
    const onChange = vi.fn();
    const models = refs.aiModels.filter(isPickableModel).map((m) => ({ slug: m.slug, name: m.name }));
    renderWith(<ModelPill value={models[0]} models={models} onChange={onChange} />, { referenceData: { data: refs, reloadQuietly } });

    await userEvent.click(screen.getByTestId("composer-model-pill"));
    expect(reloadQuietly).toHaveBeenCalled();
    expect(screen.getByTestId("composer-format-model")).not.toHaveTextContent(/subscription|Opus|Astra/);
    const claude = screen.getByTestId("composer-model-section-claude");
    expect(claude).toHaveTextContent("Claude subscription");
    expect(within(claude).getAllByRole("radio").map((r) => r.textContent)).toEqual([
      "Claude Opus 5.6Opus writes, Sonnet and Haiku assist",
      "Claude Sonnet 5.6Sonnet writes, Sonnet and Haiku assist",
    ]);
    const codex = screen.getByTestId("composer-model-section-codex");
    expect(codex).not.toHaveTextContent("(subscription)");
    expect(within(codex).getByRole("radio", { name: "ChatGPT 6.2 Sol" })).toBeDisabled();
    expect(within(codex).getByRole("radio", { name: "ChatGPT 6.3 Astra" })).toBeDisabled();
    expect(await screen.findByTestId("model-section-status-codex")).toHaveTextContent("Not logged in.Connect account");
    expect(screen.queryByRole("button", { name: "Copy command" })).not.toBeInTheDocument();
    // A connected subscription offers nothing here: its account is Settings' to change.
    expect(screen.queryByTestId("model-section-status-claude")).not.toBeInTheDocument();
    await userEvent.click(within(claude).getByRole("radio", { name: "Claude Sonnet 5.6" }));
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ slug: "claude-subscription-sonnet", name: "Claude Sonnet 5.6 (subscription)" }));
  });

  it("the dropdown: only a logged-out section offers to connect its account", async () => {
    closeSubscriptionLogin();
    const refs = makeSubscriptionReferenceData({ claude: "ready", codex: "logged_out" });
    const onSelectModel = vi.fn();
    function Target() { return <output>{useSubscriptionLoginTarget() ?? "none"}</output>; }
    renderWith(<><ModelDropdown models={refs.aiModels} selectedModel={null} onSelectModel={onSelectModel} /><Target /></>,
      { referenceData: { data: refs }, wrappers: desktop });
    await userEvent.click(screen.getByRole("button", { name: "Model" }));
    expect(await screen.findByTestId("model-section-claude")).not.toHaveTextContent(/Connect|Reconnect|Log out/);
    await userEvent.click(await screen.findByRole("menuitem", { name: "Connect account" }));
    expect(screen.getByRole("status")).toHaveTextContent("codex");
    expect(onSelectModel).not.toHaveBeenCalled();
  });

  it("the pill names its subscription model, and a held unready one as such", () => {
    const refs = makeSubscriptionReferenceData({ claude: "limited" });
    const models = refs.aiModels.filter(isPickableModel).map((m) => ({ slug: m.slug, name: m.name }));
    const { rerender } = renderWith(
      <ModelPill value={{ slug: "claude-subscription-sonnet", name: "Claude Sonnet 5.6 (subscription)" }} models={models} onChange={vi.fn()} />,
      { referenceData: { data: refs } },
    );
    const pill = screen.getByTestId("composer-model-pill");
    expect(pill).toHaveTextContent(/^Claude Sonnet 5.6$/);
    expect(pill).toHaveAccessibleName("Model: Claude Sonnet 5.6 (subscription, usage limit reached)");
    expect(screen.getByTestId("model-not-ready-dot")).toBeInTheDocument();
    rerender(<ModelPill value={{ slug: "codex-subscription-astra", name: "ChatGPT 6.3 Astra (subscription)" }} models={models} onChange={vi.fn()} />);
    expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName("Model: ChatGPT 6.3 Astra (subscription, not logged in)");
  });

  it("with the local AI service down, its start command shows once", async () => {
    const refs = makeSubscriptionReferenceData({ claude: "unavailable", codex: "unavailable" });
    renderWith(<ModelDropdown models={refs.aiModels} selectedModel={null} onSelectModel={vi.fn()} />, { referenceData: { data: refs }, wrappers: desktop });
    await userEvent.click(screen.getByRole("button", { name: "Model" }));
    await screen.findByTestId("model-section-codex");
    expect(document.querySelectorAll("code")).toHaveLength(1);
    expect(document.querySelector("code")).toHaveTextContent(START_COMMAND);
    expect(screen.getAllByRole("menuitem", { name: "Copy command" })).toHaveLength(1);
    expect(screen.getByTestId("model-section-codex")).toHaveTextContent("Local AI isn't running.");
  });

  it("the dropdown: sections after the API models, each writer a row, an unready one off", async () => {
    const refs = makeSubscriptionReferenceData({ claude: "ready", codex: "unavailable" });
    const onSelectModel = vi.fn();
    renderWith(
      <ModelDropdown models={refs.aiModels} selectedModel={{ slug: "claude-subscription", name: "Claude Opus 5.6 (subscription)" }} onSelectModel={onSelectModel} />,
      { referenceData: { data: refs }, wrappers: desktop },
    );
    await userEvent.click(screen.getByRole("button", { name: "Claude Opus 5.6 (subscription)" }));
    expect(await screen.findByTestId("model-section-codex")).toHaveTextContent("Local AI isn't running.");
    expect(screen.getByRole("menuitem", { name: "ChatGPT 6.2 Sol" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("menuitem", { name: "ChatGPT 6.3 Astra" })).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(screen.getByRole("menuitem", { name: "Claude Sonnet 5.6" }));
    expect(onSelectModel).toHaveBeenCalledWith({ slug: "claude-subscription-sonnet", name: "Claude Sonnet 5.6 (subscription)", picked: true });
  });
});

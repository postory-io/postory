/** The composer's model pill: the chosen model's short name; a list with when to use each, closing on a pick. */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen, userEvent } from "@/test/render";

import { ModelPill } from "./ModelPill";

/** The live catalog's prices; undefined: nothing is sold here. */
let costs: unknown;
vi.mock("@/hooks/useCreditCosts", () => ({ useCreditCosts: () => costs }));
beforeEach(() => {
  costs = undefined;
});

const MODELS = [
  { slug: "sonnet", name: "Claude Sonnet 5.6", short: "Sonnet 5.6" },
  { slug: "luna", name: "GPT-6 Luna", short: "GPT-6 Luna" },
  { slug: "brand-new", name: "Brand New 1" },
];

describe("ModelPill", () => {
  it("shows the short name, and each model's line and mark; a model it does not know shows its name alone", async () => {
    renderWithProviders(<ModelPill value={MODELS[0]} models={MODELS} onChange={vi.fn()} />);
    const pill = screen.getByTestId("composer-model-pill");
    expect(pill).toHaveTextContent(/^Sonnet 5\.6$/);
    expect(pill).toHaveAccessibleName("Model: Claude Sonnet 5.6");
    await userEvent.click(pill);
    expect(screen.getByRole("radio", { name: "Claude Sonnet 5.6" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Claude Sonnet 5.6" })).toHaveAccessibleDescription("Clear, polished everyday posts");
    expect(screen.getByRole("radio", { name: "GPT-6 Luna" })).toHaveAccessibleDescription("Fastest Quick posts and small edits");
    expect(screen.getByRole("radio", { name: "Brand New 1" })).not.toHaveAccessibleDescription();
  });

  it("says what a message and each post cost on every model the catalog prices", async () => {
    costs = { chat: 7, first_post: 2, chat_models: [{ slug: "sonnet", name: "Claude Sonnet 5.6", message: 10, post: 2 }, { slug: "luna", name: "GPT-6 Luna", message: 1, post: 1 }] };
    renderWithProviders(<ModelPill value={MODELS[0]} models={MODELS} onChange={vi.fn()} />);
    await userEvent.click(screen.getByTestId("composer-model-pill"));
    expect(screen.getByRole("radio", { name: "Claude Sonnet 5.6" })).toHaveAccessibleDescription(/10 credits, \+2 per post$/);
    expect(screen.getByRole("radio", { name: "GPT-6 Luna" })).toHaveAccessibleDescription(/1 credit, \+1 per post$/);
    expect(screen.getByRole("radio", { name: "Brand New 1" })).not.toHaveAccessibleDescription();
  });

  it("closes on a click, giving the focus back; arrows choose and keep it open", async () => {
    const onChange = vi.fn();
    renderWithProviders(<ModelPill value={MODELS[0]} models={MODELS} onChange={onChange} />);
    await userEvent.click(screen.getByTestId("composer-model-pill"));
    screen.getByRole("radio", { name: "Claude Sonnet 5.6" }).focus();
    await userEvent.keyboard("{ArrowDown}");
    expect(onChange).toHaveBeenLastCalledWith(MODELS[1]);
    expect(screen.getByRole("radio", { name: "GPT-6 Luna" })).toHaveFocus();
    await userEvent.click(screen.getByRole("radio", { name: "Brand New 1" }));
    expect(onChange).toHaveBeenLastCalledWith(MODELS[2]);
    expect(screen.queryByRole("radiogroup")).toBeNull();
    expect(screen.getByTestId("composer-model-pill")).toHaveFocus();
  });
});

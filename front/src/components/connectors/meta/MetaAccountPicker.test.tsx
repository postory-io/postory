import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { MetaAccountPicker } from "@/components/connectors/meta/MetaAccountPicker";
import { renderWithProviders } from "@/test/render";
import type { MetaCandidate } from "@/services/metaConnect";

function candidate(over: Partial<MetaCandidate> = {}): MetaCandidate {
  return { id: "p1", kind: "page", name: "Reverie", already_connected: false, ...over };
}

function renderPicker(props: Partial<Parameters<typeof MetaAccountPicker>[0]> = {}) {
  const handlers = {
    onSubmit: vi.fn<(ids: string[]) => void>(),
    onCancel: vi.fn(),
    onRetry: vi.fn(),
    onUseInstagramLogin: vi.fn(),
  };
  renderWithProviders(
    <MetaAccountPicker network="facebook" candidates={[]} emptyReason={null} busy={false} {...handlers} {...props} />,
  );
  return handlers;
}

describe("MetaAccountPicker", () => {
  it("Facebook: several Pages are picked together and sent as one select", async () => {
    const { onSubmit } = renderPicker({
      candidates: [candidate({ id: "p1", name: "Reverie" }), candidate({ id: "p2", name: "Second" })],
    });
    const submit = screen.getByTestId("meta-picker-submit");
    expect(submit).toBeDisabled();
    expect(submit).toHaveTextContent(/^Connect$/);
    const [first, second] = screen.getAllByRole("checkbox");
    await userEvent.click(first);
    await userEvent.click(second);
    expect(submit).toHaveTextContent(/^Connect 2 Pages$/);
    await userEvent.click(submit);
    expect(onSubmit).toHaveBeenCalledWith(["p1", "p2"]);
  });

  it("Instagram: one account at a time, its @username and Page shown", async () => {
    const { onSubmit } = renderPicker({
      network: "instagram",
      candidates: [
        candidate({ id: "ig1", kind: "instagram", name: "Reverie IG", username: "reverie", page_name: "Reverie" }),
        candidate({ id: "ig2", kind: "instagram", name: "Other", username: "other" }),
      ],
    });
    expect(screen.getByText("@reverie · Page: Reverie")).toBeInTheDocument();
    const [first, second] = screen.getAllByRole("radio");
    await userEvent.click(first);
    await userEvent.click(second);
    expect(first).toHaveAttribute("aria-checked", "false");
    expect(second).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByTestId("meta-picker-submit"));
    expect(onSubmit).toHaveBeenCalledWith(["ig2"]);
  });

  it("a lone candidate is picked already; one already connected is marked and can be picked again", async () => {
    const { onSubmit } = renderPicker({ candidates: [candidate({ already_connected: true })] });
    expect(screen.getByRole("checkbox")).toHaveAttribute("aria-checked", "true");
    // The avatar's initials, the name, the mark.
    expect(screen.getByRole("checkbox")).toHaveTextContent(/^REReverieConnected$/);
    await userEvent.click(screen.getByTestId("meta-picker-submit"));
    expect(onSubmit).toHaveBeenCalledWith(["p1"]);
  });

  it("no Pages: says why, links to creating one, and tries again", async () => {
    const { onRetry } = renderPicker({ emptyReason: "no_pages" });
    const empty = screen.getByTestId("meta-picker-empty");
    expect(empty).toHaveTextContent("No Facebook Pages found");
    expect(empty).toHaveTextContent("Create one or ask its admin for access, then try again.");
    expect(screen.getByRole("link", { name: "Create a Page" })).toHaveAttribute(
      "href",
      "https://www.facebook.com/pages/create",
    );
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalled();
  });

  it("no Instagram linked to a Page: how to link it, and Instagram login as the way around", async () => {
    const { onUseInstagramLogin } = renderPicker({ network: "instagram", emptyReason: "no_instagram_linked" });
    expect(screen.getByTestId("meta-picker-empty")).toHaveTextContent("No Instagram account linked to your Pages");
    await userEvent.click(screen.getByRole("button", { name: "Use Instagram login" }));
    expect(onUseInstagramLogin).toHaveBeenCalled();
  });

  it("while a select is in flight nothing can be changed or sent twice", () => {
    renderPicker({ busy: true, candidates: [candidate()] });
    expect(screen.getByRole("checkbox")).toBeDisabled();
    expect(screen.getByTestId("meta-picker-submit")).toBeDisabled();
  });
});

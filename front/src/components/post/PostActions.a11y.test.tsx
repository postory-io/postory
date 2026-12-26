import { screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { renderWithAuth } from "@/test/render/auth";
import { aiModelItem } from "@/test/factories/reference";
import { CopyTextButton } from "./PostCardQuickBar";
import { RegenerateControl } from "./RegenerateDropdown";
import { ThreadAddButton } from "./PostThreadSlot";

it("names Copy and Add post controls", () => {
  renderWithAuth(
    <TooltipProvider>
      <CopyTextButton text="Ready to share" />
      <ThreadAddButton isGhost={false} platform="x" disabled={false} onClick={vi.fn()} />
    </TooltipProvider>,
    { referenceData: true },
  );

  expect(screen.getByRole("button", { name: "Copy text" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add post to thread" })).toBeInTheDocument();
});

it("names Add post by the card's networks and both Recreate branches", () => {
  const callbacks = { isProcessing: false, onRegenerate: vi.fn(), onRegenerateWithModel: vi.fn() };
  renderWithAuth(
    <TooltipProvider>
      <ThreadAddButton isGhost={false} platform={null} disabled={false} onClick={vi.fn()} />
      <RegenerateControl {...callbacks} />
      <RegenerateControl {...callbacks} models={[aiModelItem({ slug: "claude-sonnet", name: "Claude Sonnet" })]} />
    </TooltipProvider>,
  );

  expect(screen.getByRole("button", { name: "Add comment / post" })).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Recreate post" })).toHaveLength(2);
});

import { screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { renderWithAuth } from "@/test/render/auth";
import { ContentCard } from "./ContentCard";

function renderThread(partCount: number) {
  return renderWithAuth(
    <TooltipProvider>
      <ContentCard
        content="Part one"
        model={null}
        onGhostChange={vi.fn()}
        threadSlot={<div>parts</div>}
        threadMeta={{ partCount, totalChars: 20 }}
      />
    </TooltipProvider>,
    { referenceData: true },
  );
}

it("the thread badge stays as it was in English", () => {
  renderThread(3);
  expect(screen.getByText("Thread · 3 parts")).toBeInTheDocument();
});

// An account's own one post edited in a slot is no thread — no badge, counted as one post.
it("a slot with no thread meta shows no thread badge and counts its text as one post", () => {
  renderWithAuth(
    <TooltipProvider>
      <ContentCard content="Own text" model={null} platform="x" charLimit={280} onGhostChange={vi.fn()} threadSlot={<div>parts</div>} />
    </TooltipProvider>,
    { referenceData: true },
  );
  expect(screen.queryByText(/^Thread ·/)).not.toBeInTheDocument();
  expect(screen.getByText("8/280")).toBeInTheDocument();
});

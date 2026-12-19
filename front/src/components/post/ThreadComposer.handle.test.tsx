import { screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";
import { renderWithAuth } from "@/test/render/auth";
import { ThreadComposer } from "./ThreadComposer";

const twoParts = [
  { content: "First part", media: [] },
  { content: "Second part", media: [] },
];

function renderFor(platform: string, userName: string) {
  return renderWithAuth(
    <TooltipProvider>
      <ThreadComposer postId={null} platform={platform} userName={userName} initialParts={twoParts} onChange={vi.fn()} />
    </TooltipProvider>,
  );
}

// Part 2's header read "@t104_fb" for a Facebook Page.
it("heads part 2 with the account by its network's handle prefix", () => {
  setNetworksCatalog(networksCatalog());
  const { unmount } = renderFor("facebook", "t104_fb");
  expect(screen.getByText("t104_fb")).toBeInTheDocument();
  expect(screen.queryByText("@t104_fb")).not.toBeInTheDocument();
  unmount();

  renderFor("x", "me_x");
  expect(screen.getByText("@me_x")).toBeInTheDocument();
});

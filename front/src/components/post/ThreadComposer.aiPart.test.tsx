/** Which part an AI file made in a chat's thread card is asked for: its own saved one, never part 1's. */
import { screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { renderWithAuth } from "@/test/render/auth";
import { ThreadComposer } from "./ThreadComposer";

vi.mock("@/components/media/AiVideoButton", () => ({
  AiVideoButton: ({ segmentId, postId }: { segmentId?: string | null; postId?: string | null }) => (
    <i data-testid="ai-video" data-segment={segmentId ?? ""} data-post={postId ?? ""} />
  ),
}));

it("asks for a chat part's video on that part's segment, and leaves a part not saved yet as it was", async () => {
  renderWithAuth(
    <TooltipProvider>
      <ThreadComposer
        postId="shadow"
        sessionId="chat"
        platform="x"
        aiImageEnabled
        ensurePostId={async () => "shadow"}
        initialParts={[
          { content: "First", media: [] },
          { content: "Second", media: [], segmentId: "seg-2" },
          { content: "Third", media: [] },
        ]}
        onChange={vi.fn()}
      />
    </TooltipProvider>,
  );
  const buttons = await screen.findAllByTestId("ai-video");
  expect(buttons.map((el) => [el.dataset.segment, el.dataset.post])).toEqual([["", "shadow"], ["seg-2", "shadow"], ["", ""]]);
});

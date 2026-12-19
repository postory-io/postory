import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { renderWithAuth } from "@/test/render/auth";
import { ThreadComposer } from "./ThreadComposer";

function renderThread(onChange = vi.fn()) {
  renderWithAuth(
    <TooltipProvider>
      <ThreadComposer
        postId={null}
        platform="x"
        initialParts={[
          { content: "First part", media: [] },
          { content: "Second part", media: [] },
          { content: "", media: [] },
        ]}
        onChange={onChange}
      />
    </TooltipProvider>,
  );
  return onChange;
}

it("names each part card's rail controls", () => {
  renderThread();

  expect(screen.getByRole("button", { name: "Move part 1 up" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Move part 2 up" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Move part 3 down" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Remove part 2" })).toBeEnabled();
  // Each card has its own bar: one Media menu, B/I/U and emoji, and its count.
  const part2 = screen.getAllByTestId("thread-part")[1];
  expect(within(part2).getByTestId("composer-media-menu")).toBeInTheDocument();
  expect(within(part2).getByRole("button", { name: "Bold" })).toBeInTheDocument();
  expect(within(part2).getByRole("button", { name: "Insert emoji" })).toBeInTheDocument();
  expect(within(part2).getByTestId("part-counter")).toHaveTextContent("11 / 280");
});

it("asks before removing a part with text, and removes an empty one at once", async () => {
  const onChange = renderThread();

  await userEvent.click(screen.getByRole("button", { name: "Remove part 2" }));
  const confirm = await screen.findByTestId("part-remove-confirm");
  expect(confirm).toHaveTextContent("Remove part 2?");
  expect(screen.getAllByTestId("thread-part")).toHaveLength(3);
  await userEvent.click(within(confirm).getByRole("button", { name: "Remove" }));
  expect(screen.getAllByTestId("thread-part")).toHaveLength(2);
  expect(onChange.mock.lastCall?.[0].map((part: { content: string }) => part.content)).toEqual(["First part", ""]);

  // The empty part (now part 2) goes with no question: the thread un-threads.
  await userEvent.click(screen.getByRole("button", { name: "Remove part 2" }));
  expect(screen.queryByTestId("part-remove-confirm")).toBeNull();
});

it("styles its own card's text with B", async () => {
  const onChange = renderThread();
  const part1 = screen.getAllByTestId("thread-part")[0];
  const box = within(part1).getByRole("textbox") as HTMLTextAreaElement;
  box.setSelectionRange(0, 5);
  await userEvent.click(within(part1).getByRole("button", { name: "Bold" }));
  expect(onChange.mock.lastCall?.[0][0].content).toBe("𝗙𝗶𝗿𝘀𝘁 part");
});

it("keeps keyboard focus when a part is removed or moved to an end", async () => {
  renderThread();
  const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));

  // Removed, its trash is gone: focus lands in the text of the part before it.
  await userEvent.click(screen.getByRole("button", { name: "Remove part 3" }));
  await frame();
  expect(document.activeElement).toBe(within(screen.getAllByTestId("thread-part")[1]).getByRole("textbox"));

  // Confirmed, the same.
  await userEvent.click(screen.getByRole("button", { name: "Remove part 2" }));
  await userEvent.click(within(await screen.findByTestId("part-remove-confirm")).getByRole("button", { name: "Remove" }));
  await frame();
  expect(document.activeElement?.tagName).toBe("TEXTAREA");
});

it("moves focus to the other arrow when a part reaches an end", async () => {
  renderThread();
  const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));

  await userEvent.click(screen.getByRole("button", { name: "Move part 2 up" }));
  await frame();
  // Now part 1, its ↑ is disabled: focus is on its ↓.
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move part 1 down" }));
});

/** The work panel's Media tab: a click opens the file, the paperclip adds it to the message, ticks select, and the ticked
 * files are deleted together — what they take (posts, chats, elements, skills) named before the confirm, as in the
 * Media library; files posts came to hold since that read asked about once more, then forced. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { ApiError } from "@/services/apiError";
import type { ChatMessage } from "@/types/session";

import { StudioMediaTab, type StudioMediaActions } from "./StudioMediaTab";

vi.mock("@/components/media/useAiVideoGeneration", () => ({ useAiVideoGeneration: () => ({ catalogue: null }) }));
vi.mock("@/components/media/useAiImageModels", () => ({ useAiImageModels: () => null }));
vi.mock("@/components/elements/useAddAsElement", () => ({ useAddAsElement: () => ({ start: vi.fn(), busy: false, dialog: null }) }));
vi.mock("@/components/ui/tooltip", () => ({
  Hint: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
const openUpgrade = vi.hoisted(() => vi.fn(() => false));
vi.mock("@/components/billing/plans/usePlanGate", () => ({ usePlanGate: () => ({ upgradeFor: () => null, openUpgrade }) }));
const impact = vi.hoisted(() => vi.fn());
vi.mock("@/services/chatAttachments", async (original) => ({
  ...(await original<typeof import("@/services/chatAttachments")>()),
  deleteEverywhereImpact: impact,
}));
const NOTHING = { files: 2, bytes: 2048, posts: [], chats: [], elements: [], skills: [] };
const IN_POSTS = { ...NOTHING, posts: [{ id: "p1", title: "Launch day" }, { id: "p2", title: "" }] };

const messages = [
  { type: "user", content: "", timestamp: "2026-12-06T10:00:00Z", attachments: [{ id: "a1", n: 1, url: "https://r2/a1.jpg" }, { id: "a2", n: 2, url: "https://r2/a2.jpg" }] },
] as ChatMessage[];

function setup(remove: StudioMediaActions["remove"] = vi.fn().mockResolvedValue(undefined), shown = messages) {
  const actions = {
    attach: vi.fn(), showInChat: vi.fn(), compose: vi.fn(), image: {} as never, remove, reload: vi.fn().mockResolvedValue(undefined),
  } satisfies StudioMediaActions;
  render(
    <IntlProvider locale="en" messages={enMessages}>
      <StudioMediaTab messages={shown} busy={false} actions={actions} />
    </IntlProvider>,
  );
  return actions;
}

describe("StudioMediaTab", () => {
  it("shows the newest file first; a click opens the file and only the paperclip adds it to the message", () => {
    const actions = setup();
    const tiles = screen.getAllByTestId("studio-media-tile");
    expect(tiles.map((tile) => tile.getAttribute("data-media-id"))).toEqual(["a2", "a1"]);
    fireEvent.click(screen.getByRole("button", { name: "Open Photo 2" }));
    expect(actions.attach).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    fireEvent.click(screen.getAllByTestId("studio-media-quick-attach")[1]);
    expect(actions.attach).toHaveBeenLastCalledWith([expect.objectContaining({ id: "a1" })]);
  });

  it("toggles a tile on click once something is ticked", () => {
    const actions = setup();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Photo 1" }));
    fireEvent.click(screen.getByRole("button", { name: "Photo 2" }));
    expect(actions.attach).not.toHaveBeenCalled();
    expect(screen.getByTestId("studio-media-clear")).toHaveTextContent("2 selected");
  });

  it("names the posts that lose the ticked files before the delete, then deletes them with force at one press", async () => {
    impact.mockResolvedValue(IN_POSTS);
    const remove = vi.fn().mockResolvedValue(undefined);
    setup(remove);
    fireEvent.click(screen.getByTestId("studio-media-select-all"));
    fireEvent.click(screen.getByTestId("studio-media-bulk-delete-everywhere"));
    const dialog = screen.getByTestId("delete-everywhere-dialog");
    await waitFor(() => expect(within(dialog).getByTestId("media-impact")).toHaveTextContent("Post: Launch day"));
    expect(impact).toHaveBeenCalledWith(["a2", "a1"]);
    expect(screen.getByTestId("delete-everywhere-text")).toHaveTextContent("from the places below");
    fireEvent.click(within(dialog).getByTestId("delete-everywhere-confirm"));
    await waitFor(() => expect(remove).toHaveBeenCalledTimes(2));
    expect(remove.mock.calls.every(([, options]) => options?.force === true && options?.everywhere === true)).toBe(true);
  });

  it("deletes the ticked files everywhere, asking once more about those posts came to hold since the read", async () => {
    impact.mockResolvedValueOnce(NOTHING).mockResolvedValue(IN_POSTS);
    const remove = vi.fn(async (photo: { id: string }, options?: { force?: boolean }) => {
      if (photo.id === "a1" && !options?.force) throw new ApiError(409, { code: "asset_in_use", post_ids: ["p1", "p2"] });
    });
    const actions = setup(remove);
    fireEvent.click(screen.getByTestId("studio-media-select-all"));
    fireEvent.click(screen.getByTestId("studio-media-bulk-delete-everywhere"));
    const dialog = screen.getByTestId("delete-everywhere-dialog");
    expect(dialog).toHaveTextContent("Delete 2 files everywhere?");
    await waitFor(() => expect(within(dialog).getByTestId("delete-everywhere-confirm")).toBeEnabled());
    fireEvent.click(within(dialog).getByTestId("delete-everywhere-confirm"));
    await waitFor(() => expect(screen.getByTestId("media-impact")).toHaveTextContent("Post: Launch day"));
    expect(screen.getByTestId("delete-everywhere-confirm")).toHaveTextContent("Delete anyway");
    expect(remove).toHaveBeenCalledTimes(2);
    expect(actions.reload).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByTestId("delete-everywhere-confirm")).toBeEnabled());
    fireEvent.click(screen.getByTestId("delete-everywhere-confirm"));
    await waitFor(() => expect(remove).toHaveBeenCalledTimes(4));
    // The tab's messages did not change here, so both are still listed: the second pass forces both still shown.
    expect(remove.mock.calls.slice(2).every(([, options]) => options?.force === true)).toBe(true);
  });

  it("Change video asks the plan first, as Recreate in 1080p does, and fills the composer only on one that has it", async () => {
    const video = [{ type: "user", content: "", timestamp: "2026-12-06T10:00:00Z", attachments: [{ id: "v1", n: 1, url: "https://r2/v1.mp4", video: true, seconds: 6 }] }] as ChatMessage[];
    const actions = setup(undefined, video);
    const user = userEvent.setup();
    const press = async () => {
      await user.click(screen.getByTestId("studio-media-more"));
      await user.click(await screen.findByTestId("studio-media-change"));
    };

    openUpgrade.mockReturnValueOnce(true);
    await press();
    expect(openUpgrade).toHaveBeenLastCalledWith("video_editing");
    expect(actions.compose).not.toHaveBeenCalled();

    await press();
    expect(actions.compose).toHaveBeenCalledOnce();
  });
});

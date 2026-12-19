import { beforeEach, expect, it, vi } from "vitest";
import { act, renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render";
import { toast } from "sonner";
import { ApiError } from "@/services/api";
import { ChatPanel, StudioProjectsButton } from "./ChatPanel";
import { RAIL_WRITE_TIMEOUT_MS } from "../StudioProjectRow";

const mocks = vi.hoisted(() => ({
  remove: vi.fn(), rename: vi.fn(), push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push }),
  usePathname: () => "/studio/project-1",
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/contexts/ProcessingSessionContext", () => ({
  useProcessingSession: () => ({ processingSessionIds: new Set() }),
}));
vi.mock("@/components/layout/topbar/AppTopBar", () => ({ AppTopBar: () => null, MenuButton: () => null }));
vi.mock("@/hooks/useStudioProjects", () => ({
  useStudioProjects: () => ({
    projects: [{
      id: "project-1", kind: "ai", title: "Test project", preview: null,
      accounts: [], activityState: "idle",
      createdAt: "2026-10-24T00:00:00Z", updatedAt: "2026-10-24T00:00:00Z",
      appealCaseId: null,
    }],
    isLoading: false, isLoadingMore: false, error: false, hasMore: false,
    loadMore: vi.fn(), refetch: vi.fn(), remove: mocks.remove, rename: mocks.rename,
  }),
}));

beforeEach(() => {
  mocks.remove.mockReset();
  mocks.rename.mockReset();
  mocks.push.mockReset();
  vi.mocked(toast.error).mockReset();
});

async function openDelete() {
  renderWithProviders(<ChatPanel><StudioProjectsButton /><div>Editor</div></ChatPanel>);
  await userEvent.click(screen.getByRole("button", { name: "Chats" }));
  await userEvent.click(screen.getByRole("button", { name: "Chat actions for Test project" }));
  await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
}

it("shows the publish conflict inside the dialog and keeps the dialog and project", async () => {
  const detail = "A post in this project is still being published. Delete the project once that finishes.";
  mocks.remove.mockRejectedValue(new ApiError(409, detail));
  await openDelete();
  expect(screen.getByText(/Scheduled auto-publishing still runs unless you cancel it there; reminders also remain/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Delete" }));

  const dialog = screen.getByRole("alertdialog", { name: "Delete chat?" });
  await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent(detail));
  expect(screen.getByText("Test project")).toBeInTheDocument();
  expect(mocks.push).not.toHaveBeenCalled();
});

it("leaves the pending state on a failed delete: the error shows, Delete retries, Cancel closes", async () => {
  mocks.remove.mockRejectedValueOnce(new ApiError(500, "Internal Server Error"));
  await openDelete();
  await userEvent.click(screen.getByRole("button", { name: "Delete" }));

  const dialog = screen.getByRole("alertdialog", { name: "Delete chat?" });
  await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent("Chat couldn’t be deleted."));
  expect(within(dialog).getByRole("button", { name: "Delete" })).toBeEnabled();
  expect(within(dialog).queryByText("Deleting…")).not.toBeInTheDocument();
  expect(toast.error).not.toHaveBeenCalled();

  // The retry goes through: the dialog closes and the open chat leaves for Home.
  mocks.remove.mockResolvedValueOnce(undefined);
  await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  expect(mocks.remove).toHaveBeenCalledTimes(2);
  expect(mocks.push).toHaveBeenCalledWith("/app");
});

/** A request that never answers: it rejects only when its signal aborts. */
// As apiRequest does: a request that never answers, and whose abort settles nothing either
// (it hands an aborted fetch back as a promise that never settles). The fetch is aborted.
const hanging = (signal?: AbortSignal) => new Promise<void>(() => {
  expect(signal).toBeInstanceOf(AbortSignal);
});

it("holds a pending delete (no Cancel, no Escape), ends it at the client timeout with the error, and the retry deletes", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let sent: AbortSignal | undefined;
    mocks.remove.mockImplementationOnce((_kind: string, _id: string, signal?: AbortSignal) => { sent = signal; return hanging(signal); });
    await openDelete();
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));

    const dialog = screen.getByRole("alertdialog", { name: "Delete chat?" });
    expect(await within(dialog).findByText("Deleting…")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled();
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog", { name: "Delete chat?" })).toBeInTheDocument();
    expect(mocks.push).not.toHaveBeenCalled();

    await act(async () => { await vi.advanceTimersByTimeAsync(RAIL_WRITE_TIMEOUT_MS); });
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Chat couldn’t be deleted.");
    expect(sent?.aborted).toBe(true);
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(within(dialog).getByRole("button", { name: "Delete" })).toBeEnabled();

    mocks.remove.mockResolvedValueOnce(undefined);
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(mocks.push).toHaveBeenCalledWith("/app");
  } finally {
    vi.useRealTimers();
  }
});

it("cancels a failed delete, and a reopened dialog starts without the old error", async () => {
  mocks.remove.mockRejectedValueOnce(new Error("network failed"));
  await openDelete();
  await userEvent.click(screen.getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Chat couldn’t be deleted."));
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());

  await userEvent.click(screen.getByRole("button", { name: "Chat actions for Test project" }));
  await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("holds a pending rename the same way and ends it at the client timeout", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    mocks.rename.mockImplementationOnce((_k: string, _i: string, _t: string, signal?: AbortSignal) => hanging(signal));
    renderWithProviders(<ChatPanel><StudioProjectsButton /><div>Editor</div></ChatPanel>);
    await userEvent.click(screen.getByRole("button", { name: "Chats" }));
    await userEvent.click(screen.getByRole("button", { name: "Chat actions for Test project" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    const dialog = screen.getByRole("dialog", { name: "Rename chat" });
    await userEvent.type(within(dialog).getByRole("textbox"), " 2");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save name" }));
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled());
    expect(within(dialog).getByRole("button", { name: "Close" })).toBeDisabled();
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("dialog", { name: "Rename chat" })).toBeInTheDocument();

    await act(async () => { await vi.advanceTimersByTimeAsync(RAIL_WRITE_TIMEOUT_MS); });
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Chat name couldn’t be changed.");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(within(dialog).getByRole("button", { name: "Close" })).toBeEnabled();
  } finally {
    vi.useRealTimers();
  }
});

it("keeps the rename dialog open with its error on a failed rename, and saves on retry", async () => {
  mocks.rename.mockRejectedValueOnce(new ApiError(500, "Internal Server Error"));
  renderWithProviders(<ChatPanel><StudioProjectsButton /><div>Editor</div></ChatPanel>);
  await userEvent.click(screen.getByRole("button", { name: "Chats" }));
  await userEvent.click(screen.getByRole("button", { name: "Chat actions for Test project" }));
  await userEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
  const dialog = screen.getByRole("dialog", { name: "Rename chat" });
  const input = within(dialog).getByRole("textbox");
  await userEvent.clear(input);
  await userEvent.type(input, "New name");
  await userEvent.click(within(dialog).getByRole("button", { name: "Save name" }));

  await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent("Chat name couldn’t be changed."));
  expect(within(dialog).getByRole("button", { name: "Save name" })).toBeEnabled();

  mocks.rename.mockResolvedValueOnce(undefined);
  await userEvent.click(within(dialog).getByRole("button", { name: "Save name" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Rename chat" })).not.toBeInTheDocument());
  expect(mocks.rename).toHaveBeenLastCalledWith("ai", "project-1", "New name", expect.any(AbortSignal));
});

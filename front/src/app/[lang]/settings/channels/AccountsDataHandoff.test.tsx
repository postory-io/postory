import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders, waitFor } from "@/test/render";
import { AccountsDataHandoff } from "./AccountsDataHandoff";

const mocks = vi.hoisted(() => ({ list: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
  useRouter: () => ({ push: mocks.push }),
}));
vi.mock("@/services/connectors", () => ({ listConnectors: mocks.list }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
beforeEach(async () => {
  mocks.list.mockReset();
  mocks.push.mockReset();
  const { toast } = await import("sonner");
  vi.mocked(toast.error).mockReset();
  window.history.replaceState(null, "", "/settings/channels");
});

/** The old drawer deep link now lands on the account's Data page. */
describe("Accounts data handoff", () => {
  it("waits for owned accounts, consumes only its URL fields, and opens the Data page", async () => {
    let resolve!: (value: { connectors: { id: string; platform: string }[] }) => void;
    mocks.list.mockReturnValue(new Promise((done) => { resolve = done; }));
    window.history.replaceState(null, "", "/settings/channels?data=mine&tab=import&connect=bluesky&reconnect=1#account-list");
    renderWithProviders(<AccountsDataHandoff />);
    expect(window.location.search).toContain("data=mine");
    resolve({ connectors: [{ id: "mine", platform: "x" }] });
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/accounts/mine/data"));
    expect(window.location.search).toBe("?connect=bluesky&reconnect=1");
    expect(window.location.hash).toBe("#account-list");
  });

  it("keeps ?tab=activity and drops the retired tabs", async () => {
    mocks.list.mockResolvedValue({ connectors: [{ id: "mine", platform: "x" }] });
    window.history.replaceState(null, "", "/settings/channels?data=mine&tab=activity");
    renderWithProviders(<AccountsDataHandoff />);
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/accounts/mine/data?tab=activity"));
  });

  it("resolves ?data=first to the owner's first X connection, else the first Threads or Bluesky one", async () => {
    mocks.list.mockResolvedValue({ connectors: [{ id: "th", platform: "threads" }, { id: "x-1", platform: "x" }] });
    window.history.replaceState(null, "", "/settings/channels?data=first&tab=import");
    const view = renderWithProviders(<AccountsDataHandoff />);
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/accounts/x-1/data"));
    view.unmount();

    mocks.list.mockResolvedValue({ connectors: [{ id: "li", platform: "linkedin" }, { id: "bs", platform: "bluesky" }] });
    window.history.replaceState(null, "", "/settings/channels?data=first");
    renderWithProviders(<AccountsDataHandoff />);
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/accounts/bs/data"));
  });

  it.each([
    ["first", [], "Connect an X, Threads, Bluesky, Instagram, Facebook, TikTok or Pinterest channel first"],
    ["gone", [{ id: "x-1", platform: "x" }], "That channel is no longer connected"],
  ])("says why ?data=%s opened nothing", async (requested, connectors, message) => {
    mocks.list.mockResolvedValue({ connectors });
    window.history.replaceState(null, "", `/settings/channels?data=${requested}`);
    renderWithProviders(<AccountsDataHandoff />);
    const { toast } = await import("sonner");
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message));
    expect(mocks.push).not.toHaveBeenCalled();
  });
});

import { useEffect } from "react";
import { act, fireEvent, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SecondaryRailProvider, useSecondaryRailSlot } from "@/components/layout/SecondaryRail";
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render";
import { setPathname } from "@/test/setup";

import { useStudioRail } from "../StudioRailContext";
import { ChatPanel, StudioProjectsButton } from "./ChatPanel";
import { CLOSE_DELAY_MS, OPEN_DELAY_MS, PINNED_KEY } from "./useChatPanelState";

vi.mock("@/contexts/ProcessingSessionContext", () => ({
  useProcessingSession: () => ({ processingSessionIds: new Set(["chat-2"]) }),
}));
vi.mock("@/components/layout/topbar/AppTopBar", () => ({ AppTopBar: () => null, MenuButton: () => null }));
vi.mock("@/hooks/useStudioProjects", () => {
  const project = (id: string, title: string) => ({
    id, kind: "ai", title, preview: null, accounts: [], activityState: "idle", createdAt: "2026-11-16T00:00:00Z",
    updatedAt: "2026-11-16T00:00:00Z", appealCaseId: null,
  });
  const projects = [project("chat-1", "Launch week posts"), project("chat-2", "A thread from a video")];
  return {
    // The search is the server's: the mock answers it by title.
    useStudioProjects: (query = "") => ({
      projects: projects.filter((p) => p.title.toLowerCase().includes(query.toLowerCase())), isLoading: false, isLoadingMore: false, error: false, hasMore: false,
      loadMore: vi.fn(), refetch: vi.fn(), remove: vi.fn(), rename: vi.fn(),
    }),
  };
});

const realMatchMedia = window.matchMedia;
function setWide(wide: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: wide, media: query, onchange: null,
    addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
  })) as never;
}

/** The shell's slot beside the page, as AppShell's ShellFrame wires it. */
function Shell({ children }: { children: React.ReactNode }) {
  const { setTarget, api } = useSecondaryRailSlot();
  return (
    <SecondaryRailProvider value={api}>
      <div ref={setTarget} data-testid="slot" />
      <div>{children}</div>
    </SecondaryRailProvider>
  );
}

function HideRail() {
  const { setRailHidden } = useStudioRail();
  useEffect(() => setRailHidden(true), [setRailHidden]);
  return null;
}

const renderPanel = (page: React.ReactNode = <p>page</p>) =>
  renderWithProviders(<Shell><ChatPanel>{page}</ChatPanel></Shell>);
const aside = () => screen.getByTestId("chat-panel");
/** The panel's own column in the card's body row: what the page makes room for. */
const column = () => screen.getByTestId("chat-panel-column");
/** The card takes the pointer; the aside around it does not. */
const card = () => aside().firstElementChild as HTMLElement;
const sleep = (ms: number) => act(() => new Promise((resolve) => setTimeout(resolve, ms)));
const hover = async () => {
  fireEvent(card(), new PointerEvent("pointerenter", { pointerType: "mouse" }));
  await waitFor(() => expect(aside()).toHaveAttribute("data-state", "peek"));
};

beforeEach(() => {
  setWide(true);
  setPathname("/studio/chat-1");
});
afterEach(() => {
  window.matchMedia = realMatchMedia;
});

describe("ChatPanel", () => {
  it("is collapsed by default to one button: no list, no links", () => {
    renderPanel();
    expect(aside()).toHaveAttribute("data-state", "collapsed");
    // No room reserved: the toggle floats over the page.
    expect(column()).toHaveClass("w-0");
    expect(column()).not.toHaveClass("lg:w-[264px]");
    expect(within(aside()).getAllByRole("button")).toHaveLength(1);
    expect(within(aside()).queryAllByRole("link")).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Expand chats" })).toHaveAttribute("aria-expanded", "false");
  });

  it("unfolds the whole panel over the page on hover without moving the column, and folds when the mouse leaves", async () => {
    renderPanel();
    await hover();
    expect(column()).not.toHaveClass("lg:w-[264px]");
    expect(screen.getByRole("textbox", { name: "Search chats" })).toBeInTheDocument();
    expect(within(aside()).getByRole("link", { name: "New chat" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Keep chats open" })).toHaveAttribute("aria-expanded", "true");
    fireEvent(card(), new PointerEvent("pointerleave", { pointerType: "mouse" }));
    await waitFor(() => expect(aside()).toHaveAttribute("data-state", "collapsed"));
  });

  it("an open row menu keeps the peek open after the mouse leaves for it", async () => {
    renderPanel();
    await hover();
    await userEvent.click(screen.getByRole("button", { name: "Chat actions for Launch week posts" }));
    expect(await screen.findByRole("menuitem", { name: "Rename" })).toBeInTheDocument();
    fireEvent(card(), new PointerEvent("pointerleave", { pointerType: "mouse" }));
    await sleep(CLOSE_DELAY_MS + 100);
    expect(aside()).toHaveAttribute("data-state", "peek");
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("menuitem", { name: "Rename" })).not.toBeInTheDocument());
    await waitFor(() => expect(aside()).toHaveAttribute("data-state", "collapsed"));
  });

  it("a click pins it: the column makes room from lg, and the pin is remembered", async () => {
    renderPanel();
    await userEvent.click(screen.getByRole("button", { name: /Expand chats|Keep chats open/ }));
    expect(aside()).toHaveAttribute("data-state", "pinned");
    expect(column()).toHaveClass("w-0", "lg:w-[264px]");
    expect(localStorage.getItem(PINNED_KEY)).toBe("1");
    await userEvent.click(screen.getByRole("button", { name: "Collapse chats" }));
    expect(aside()).toHaveAttribute("data-state", "collapsed");
    expect(column()).not.toHaveClass("lg:w-[264px]");
  });

  it("opens pinned when the pin was stored", () => {
    localStorage.setItem(PINNED_KEY, "1");
    renderPanel();
    expect(aside()).toHaveAttribute("data-state", "pinned");
    expect(screen.getByRole("textbox", { name: "Search chats" })).toBeInTheDocument();
  });

  // The empty search said "No projects match" in a panel called Chats.
  it("an empty search names chats", async () => {
    localStorage.setItem(PINNED_KEY, "1");
    renderPanel();
    await userEvent.type(screen.getByRole("textbox", { name: "Search chats" }), "zzz");
    expect(await screen.findByText("No chats match “zzz”.")).toBeInTheDocument();
  });

  it("a non-owner's session hides the panel and gives its room back", () => {
    renderPanel(<HideRail />);
    expect(screen.queryByTestId("chat-panel")).not.toBeInTheDocument();
    expect(screen.getByTestId("slot")).toBeEmptyDOMElement();
  });

  it("New chat opens the start page; rows open their chat; a running chat spins", async () => {
    localStorage.setItem(PINNED_KEY, "1");
    renderPanel();
    expect(within(aside()).getByRole("link", { name: "New chat" })).toHaveAttribute("href", "/app");
    const list = within(document.getElementById(screen.getByTestId("chat-panel-toggle").getAttribute("aria-controls")!)!);
    expect(list.getByRole("link", { name: /Launch week posts/ })).toHaveAttribute("href", "/studio/chat-1");
    expect(list.getByRole("link", { name: /Launch week posts/ })).toHaveAttribute("aria-current", "page");
    expect(list.getByRole("link", { name: /A thread from a video/ }).querySelector(".animate-spin")).not.toBeNull();
  });

  it("phones open the chats in a Sheet", async () => {
    // The phone button lives in the bar's start, inside the panel's children (studio/layout).
    renderPanel(<StudioProjectsButton />);
    await userEvent.click(screen.getByRole("button", { name: "Chats" }));
    const sheet = await screen.findByRole("dialog", { name: "Chats" });
    expect(within(sheet).getByRole("link", { name: /A thread from a video/ })).toHaveAttribute("href", "/studio/chat-2");
    expect(within(sheet).getByRole("link", { name: "New chat" })).toHaveAttribute("href", "/app");
  });

  it("waits out a quick pass of the mouse", async () => {
    renderPanel();
    fireEvent(card(), new PointerEvent("pointerenter", { pointerType: "mouse" }));
    fireEvent(card(), new PointerEvent("pointerleave", { pointerType: "mouse" }));
    await sleep(OPEN_DELAY_MS + 50);
    expect(aside()).toHaveAttribute("data-state", "collapsed");
  });
});

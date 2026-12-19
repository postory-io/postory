/** The Posts tab of an empty board opens and says why it is empty, never
 * silently staying on Plan; with no click there the empty board shows the Plan. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import type { StudioWorkTab } from "@/components/studio/workspace/types";
import enMessages from "@/locales/en.json";

import { StudioPostsHeaderActions, StudioPostsWorkspace, workColumn } from "./StudioPostsWorkspace";

const history = { hasArchivedPosts: false, openHistory: vi.fn() };
vi.mock("@/contexts/HistoryContext", () => ({
  useHistory: () => ({ isOpen: false, closeHistory: vi.fn(), ...history }),
}));
vi.mock("@/components/chat/HistorySheet", () => ({ HistorySheet: () => null }));
vi.mock("@/components/chat/SessionPostsPanel", () => ({ SessionPostsCardList: () => <div>cards</div> }));

vi.mock("@/components/ui/tooltip", () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipContent: () => null,
}));

const panel = () => within(screen.getByTestId("panel"));
const header = () => within(screen.getByTestId("header"));

/** The page's wiring (StudioProjectView + useStudioWorkPanel): the panel and the header toggle read one workColumn. */
function Harness({ initialTab = "plan" as StudioWorkTab, postCount = 0, mediaCount = 0, selectedPostIds = [] as string[] }) {
  const [tab, setTab] = useState<StudioWorkTab>(initialTab);
  const [asked, setAsked] = useState(false);
  const [desktopOpen, setDesktopOpen] = useState(true);
  const changeTab = (next: StudioWorkTab) => { setTab(next); setAsked(next === "posts" && postCount === 0); };
  const column = workColumn(postCount, mediaCount, desktopOpen, tab, asked);
  return (
    <IntlProvider locale="en" messages={enMessages}>
      <div data-testid="header">
        <StudioPostsHeaderActions
          postCount={postCount}
          sheetOpen={false}
          onSheetOpenChange={vi.fn()}
          column={column}
          onToggleDesktop={() => { if (postCount === 0 && column.tab !== "media") changeTab("plan"); setDesktopOpen(!column.open); }}
        />
      </div>
      <div data-testid="panel">
      <StudioPostsWorkspace
        panelProps={{} as never}
        archivedPosts={[]}
        sessionId="s1"
        selectedPostIds={selectedPostIds}
        postCount={postCount}
        isProcessing={false}
        desktopOpen={desktopOpen}
        sheetOpen={false}
        onSheetOpenChange={vi.fn()}
        onRemoveOtherPosts={vi.fn()}
        onRestoreComplete={vi.fn()}
        tab={tab}
        onTabChange={changeTab}
        emptyPostsAsked={asked}
        renderPlan={(active) => (active ? <div>plan body</div> : null)}
        renderMedia={() => <div>media body</div>}
        mediaCount={mediaCount}
        onHideColumn={() => setDesktopOpen(false)}
      />
      </div>
    </IntlProvider>
  );
}

describe("StudioPostsWorkspace on an empty board", () => {
  it("shows the Plan, then the empty Posts note when Posts is clicked", () => {
    render(<Harness />);
    expect(screen.getByText("plan body")).toBeInTheDocument();
    fireEvent.click(panel().getByRole("tab", { name: /posts/i }));
    expect(panel().getByRole("tab", { name: /posts/i })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("studio-posts-empty")).toHaveTextContent("No posts on this board yet");
    expect(screen.queryByText("plan body")).not.toBeInTheDocument();
    fireEvent.click(panel().getByRole("tab", { name: /plan/i }));
    expect(screen.getByText("plan body")).toBeInTheDocument();
  });

  it("offers the history when the project has archived posts", () => {
    history.hasArchivedPosts = true;
    render(<Harness />);
    fireEvent.click(panel().getByRole("tab", { name: /posts/i }));
    fireEvent.click(within(screen.getByTestId("studio-posts-empty")).getByRole("button", { name: "Post history" }));
    expect(history.openHistory).toHaveBeenCalled();
    history.hasArchivedPosts = false;
  });

  it("names the open tab on the wide-screen toggle: Hide posts panel on the empty Posts tab, Hide plan on the Plan", () => {
    render(<Harness />);
    expect(panel().getByRole("button", { name: "Hide plan" })).toBeInTheDocument();
    fireEvent.click(panel().getByRole("tab", { name: /posts/i }));
    fireEvent.click(panel().getByRole("button", { name: "Hide posts panel" }));
    // Closed, an empty board's toggle opens the Plan again.
    fireEvent.click(header().getByRole("button", { name: "Show plan" }));
    expect(screen.getByText("plan body")).toBeInTheDocument();
    expect(panel().getByRole("button", { name: "Hide plan" })).toBeInTheDocument();
  });

  it("keeps one toggle: in the open column's bar, in the header once closed; the keyboard's focus goes with it", async () => {
    render(<Harness initialTab="posts" postCount={2} />);
    expect(header().queryByRole("button", { name: /posts panel/ })).not.toBeInTheDocument();
    fireEvent.click(panel().getByRole("button", { name: "Hide posts panel" }));
    const show = header().getByRole("button", { name: "Show posts panel" });
    await waitFor(() => expect(show).toHaveFocus());
    fireEvent.click(show);
    await waitFor(() => expect(panel().getByRole("button", { name: "Hide posts panel" })).toHaveFocus());
  });

  it("opens the Plan in one click when the board emptied with the Posts tab left open", () => {
    render(<Harness initialTab="posts" />);
    expect(screen.queryByText("plan body")).not.toBeInTheDocument();
    fireEvent.click(header().getByRole("button", { name: "Show plan" }));
    expect(screen.getByText("plan body")).toBeInTheDocument();
  });
});

describe("StudioPostsWorkspace's Media tab", () => {
  it("opens by default on Posts when the board has posts, on Media when only the chat has files, else on the Plan", () => {
    const { unmount } = render(<Harness initialTab="posts" postCount={0} mediaCount={2} />);
    expect(screen.getByText("media body")).toBeInTheDocument();
    expect(panel().getByRole("tab", { name: /media/i })).toHaveAttribute("aria-selected", "true");
    expect(panel().getByRole("button", { name: "Hide media" })).toBeInTheDocument();
    fireEvent.click(panel().getByRole("tab", { name: /plan/i }));
    expect(screen.getByText("plan body")).toBeInTheDocument();
    unmount();
    const posts = render(<Harness initialTab="posts" postCount={2} mediaCount={2} />);
    expect(screen.queryByText("media body")).not.toBeInTheDocument();
    expect(panel().getByRole("tab", { name: /posts/i })).toHaveAttribute("aria-selected", "true");
    posts.unmount();
    render(<Harness initialTab="posts" postCount={0} mediaCount={0} />);
    expect(screen.queryByText("media body")).not.toBeInTheDocument();
    fireEvent.click(header().getByRole("button", { name: "Show plan" }));
    expect(screen.getByText("plan body")).toBeInTheDocument();
  });

  it("stays on Media on an empty board, its toggle named Hide / Show media", () => {
    render(<Harness mediaCount={2} />);
    fireEvent.click(panel().getByRole("tab", { name: /media/i }));
    expect(screen.getByText("media body")).toBeInTheDocument();
    expect(screen.queryByText("plan body")).not.toBeInTheDocument();
    fireEvent.click(panel().getByRole("button", { name: "Hide media" }));
    fireEvent.click(header().getByRole("button", { name: "Show media" }));
    expect(screen.getByText("media body")).toBeInTheDocument();
  });

  it("counts the chat's files on its tab", () => {
    render(<Harness initialTab="posts" postCount={3} mediaCount={2} />);
    expect(panel().getByRole("tab", { name: /media/i })).toHaveTextContent("02");
  });
});

describe("StudioPostsWorkspace's Remove other posts", () => {
  const removeOthers = () => panel().queryByRole("button", { name: "Remove other posts" });
  it("shows while some posts, not all, are ticked", () => {
    const { unmount } = render(<Harness initialTab="posts" postCount={3} selectedPostIds={["p1", "p3"]} />);
    expect(removeOthers()).toBeInTheDocument();
    unmount();
    render(<Harness initialTab="posts" postCount={3} selectedPostIds={["p1", "p2", "p3"]} />);
    expect(removeOthers()).not.toBeInTheDocument();
  });
  it("hides with nothing ticked", () => {
    render(<Harness initialTab="posts" postCount={3} />);
    expect(removeOthers()).not.toBeInTheDocument();
  });
});

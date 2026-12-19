/**
 * The header's Setup launcher counts and lists exactly what Home's checklist
 * does (`setupSteps` over `GET /api/home/setup`): the steps left, the same
 * words, every step numbered, the optional AI app and writing style with Skip
 * and Undo, gone once setup is finished (`start_setup_done`, or every step
 * done or skipped).
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Mock } from "vitest";

import { fireToastAction } from "@/test/fakes/toast";
import { fireEvent, renderWithProviders, screen, userEvent, waitFor } from "@/test/render";
import type { HomeSetup } from "@/components/start/band/setupSteps";
import { triedFlag, TRY_CHAPTERS, TRY_STEPS } from "@/components/start/band/trySteps";

import { OnboardingPopover } from "./OnboardingPopover";

type TestUser = {
  id: string;
  is_email_verified: boolean;
  onboarding_completed_at: string | null;
  onboarding_checklist: Record<string, unknown>;
};

const mocks = vi.hoisted(() => ({
  user: null as unknown as TestUser,
  refresh: vi.fn(),
  setup: vi.fn(),
  push: vi.fn(),
  skipAll: vi.fn(),
  show: vi.fn(),
  skip: vi.fn(),
  unskip: vi.fn(),
  flag: vi.fn(),
  readOnly: false,
  planFirst: vi.fn(() => true),
  pathname: "/calendar",
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: mocks.push }), usePathname: () => mocks.pathname }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: mocks.user, refreshUser: mocks.refresh }) }));
vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => ({ isReadOnly: mocks.readOnly, planFirst: mocks.planFirst }) }));
vi.mock("@/services/home", () => ({ getHomeSetup: mocks.setup }));
vi.mock("@/services/onboarding", () => ({
  skipAllOnboarding: mocks.skipAll,
  showOnboarding: mocks.show,
  skipOnboardingStep: mocks.skip,
  unskipOnboardingStep: mocks.unskip,
  setOnboardingFlag: mocks.flag,
}));
vi.mock("./OnboardingProgressRing", () => ({
  OnboardingProgressRing: ({
    completed,
    total,
    onClick,
    triggerRef,
  }: {
    completed: number;
    total: number;
    onClick: () => void;
    triggerRef?: React.Ref<HTMLButtonElement>;
  }) => (
    <button ref={triggerRef} onClick={onClick} data-testid="pill" data-left={total - completed}>
      Open setup
    </button>
  ),
}));
vi.mock("@/components/connectors/ConnectAccountsModal", () => ({
  ConnectAccountsModal: ({ open }: { open: boolean }) => (open ? <div role="dialog">Connect accounts</div> : null),
}));

const NOTHING: HomeSetup = {
  account_connected: false,
  connected_platforms: [],
  voice_ready: false,
  voice_connection_id: null,
  ai_connected: false,
  first_post: false,
  key_pending: false,
  signup_method: "email",
  studio_scheduled: false,
  studio_link_used: false,
  studio_image_made: false,
  studio_video_made: false,
  character_made: false,
};

const verified = (checklist: Record<string, unknown> = {}): TestUser => ({
  id: "owner",
  is_email_verified: true,
  onboarding_completed_at: null,
  onboarding_checklist: checklist,
});

/** Every "Try Postory" step tried: only setup keeps the launcher. */
const ALL_TRIED = Object.fromEntries(TRY_STEPS.map((s) => [triedFlag(s.id), "2026-12-08T10:00:00Z"]));

async function openPanel() {
  await userEvent.click(await screen.findByRole("button", { name: "Open setup" }));
  return screen.findByTestId("onboarding-popover");
}

beforeEach(() => {
  mocks.user = verified();
  mocks.readOnly = false;
  mocks.planFirst.mockClear();
  mocks.pathname = "/calendar";
  mocks.setup.mockReset().mockResolvedValue({ ...NOTHING, account_connected: true });
  mocks.skipAll.mockReset().mockResolvedValue({});
  mocks.show.mockReset().mockResolvedValue({});
  mocks.refresh.mockReset();
  mocks.push.mockReset();
  // The server's answer to a skip, as the refreshed user carries it.
  mocks.skip.mockReset().mockImplementation(async (key: string) => {
    mocks.user = { ...mocks.user, onboarding_checklist: { ...mocks.user.onboarding_checklist, [key]: "skipped" } };
    return {};
  });
  mocks.unskip.mockReset().mockImplementation(async (key: string) => {
    const rest = { ...mocks.user.onboarding_checklist };
    delete rest[key];
    mocks.user = { ...mocks.user, onboarding_checklist: rest };
    return {};
  });
  mocks.flag.mockReset().mockResolvedValue({ message: "OK" });
});

describe("an unverified user", () => {
  it("gets no Setup pill and makes no setup request", () => {
    mocks.user = { ...verified(), is_email_verified: false };
    renderWithProviders(<OnboardingPopover />);
    expect(screen.queryByRole("button", { name: "Open setup" })).not.toBeInTheDocument();
    expect(mocks.setup).not.toHaveBeenCalled();
  });

  it("gets the pill once the refreshed user comes back verified, with no reload", async () => {
    mocks.user = { ...verified(), is_email_verified: false };
    const { rerender } = renderWithProviders(<OnboardingPopover />);
    mocks.user = verified();
    rerender(<OnboardingPopover />);
    expect(await screen.findByRole("button", { name: "Open setup" })).toBeInTheDocument();
    expect(mocks.setup).toHaveBeenCalled();
  });
});

describe("one setup, the same count as Home", () => {
  it.each([
    ["n8n", false, "/settings/api-keys"],
    ["api", true, "/docs/api/quickstart"],
    ["claude", false, "/settings/ai-apps?tab=connect&client=claude-web"],
  ])("opens the suggested %s setup from the header (key pending %s)", async (client, pending, route) => {
    mocks.setup.mockResolvedValue({ ...NOTHING, setup_client: client, key_pending: pending });
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    expect(screen.getByTestId("onboarding-item-ai")).toHaveAttribute("data-next", "true");
    expect(screen.getByTestId("onboarding-progress-text")).toHaveTextContent("0 of 4 done");
    await userEvent.click(screen.getByTestId("onboarding-go-ai"));
    expect(mocks.push).toHaveBeenCalledWith(route);
  });

  it("counts all four steps; the pill carries what is left", async () => {
    renderWithProviders(<OnboardingPopover />);
    expect(await screen.findByTestId("pill")).toHaveAttribute("data-left", "3");
    await openPanel();
    expect(screen.getByTestId("onboarding-progress-text")).toHaveTextContent("1 of 4 done");
    expect(screen.getByTestId("onboarding-progress")).toHaveTextContent("1/4");
  });

  it("lists Home's steps in Home's words, each numbered; the next one is its card; the optional ones can be skipped", async () => {
    renderWithProviders(<OnboardingPopover />);
    const panel = await openPanel();

    // The account is connected: the next step is the first post, its card and button.
    expect(screen.getByTestId("onboarding-go-post")).toHaveTextContent("Write it");
    expect(panel).toHaveTextContent("Your first post");
    expect(screen.getByTestId("onboarding-item-connect")).toHaveTextContent("Connect a channel");
    expect(screen.getByTestId("onboarding-item-connect")).toHaveTextContent("Done");
    const ai = screen.getByTestId("onboarding-item-ai");
    expect(ai).toHaveTextContent("Connect ChatGPT or Claude");
    expect(ai).toHaveTextContent("Or any AI agent");
    expect(ai).toHaveTextContent("3");

    const voice = screen.getByTestId("onboarding-item-voice");
    expect(voice).toHaveTextContent("Your channel profile");
    expect(voice).toHaveTextContent("4");
    expect(panel).not.toHaveTextContent("Optional");
    expect(screen.getByTestId("onboarding-skip-ai")).toHaveTextContent("Skip");
    expect(screen.getByTestId("onboarding-skip-voice")).toHaveTextContent("Skip");
    // A needed step has no Skip.
    expect(screen.queryByTestId("onboarding-skip-post")).not.toBeInTheDocument();
  });

  it("before any account the writing style waits: no button, a hint, Skip still there", async () => {
    mocks.setup.mockResolvedValue(NOTHING);
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    const voice = screen.getByTestId("onboarding-item-voice");
    expect(voice).toHaveTextContent("Connect a channel first.");
    expect(voice.querySelector(".sp-row-main")).toBeDisabled();
    expect(screen.getByTestId("onboarding-skip-voice")).toBeEnabled();
  });

  it("Skip strikes a step through with Undo in its place, excludes it, and Undo brings it back", async () => {
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    await userEvent.click(screen.getByTestId("onboarding-skip-ai"));

    expect(mocks.skip).toHaveBeenCalledWith("connect_ai");
    await waitFor(() => expect(screen.getByTestId("onboarding-item-ai")).toHaveAttribute("data-state", "skipped"));
    expect(screen.getByTestId("onboarding-progress-text")).toHaveTextContent("1 of 3 done");
    expect(screen.queryByTestId("onboarding-skip-ai")).not.toBeInTheDocument();

    await userEvent.click(screen.getByTestId("onboarding-undo-ai"));
    expect(mocks.unskip).toHaveBeenCalledWith("connect_ai");
    await waitFor(() => expect(screen.getByTestId("onboarding-item-ai")).toHaveAttribute("data-state", "open"));
    expect(screen.getByTestId("onboarding-progress-text")).toHaveTextContent("1 of 4 done");
  });

  it("view mode has the same panel; every act in it asks for the plan instead, and the pill keeps the focus", async () => {
    mocks.readOnly = true;
    mocks.setup.mockResolvedValue(NOTHING);
    renderWithProviders(<OnboardingPopover />);
    expect(await screen.findByTestId("pill")).toHaveAttribute("data-left", "4");
    const acts = [
      () => screen.getByTestId("onboarding-go-connect"),
      () => screen.getByTestId("onboarding-item-post").querySelector("button")!,
      () => screen.getByTestId("onboarding-item-ai").querySelector("button")!,
      () => screen.getByTestId("onboarding-skip-ai"),
      () => screen.getByTestId("onboarding-try-carousel").querySelector("button")!,
      () => screen.getByTestId("onboarding-try-skip-carousel"),
    ];
    for (const [index, act] of acts.entries()) {
      await openPanel();
      await userEvent.click(act());
      expect(mocks.planFirst).toHaveBeenCalledTimes(index + 1);
      expect(screen.queryByTestId("onboarding-popover")).not.toBeInTheDocument();
      expect(screen.getByTestId("pill")).toHaveFocus();
    }
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mocks.push).not.toHaveBeenCalled();
    expect(mocks.skip).not.toHaveBeenCalled();
    expect(mocks.flag).not.toHaveBeenCalled();
  });

  it("view mode records no finished setup", async () => {
    mocks.readOnly = true;
    mocks.setup.mockResolvedValue({ ...NOTHING, account_connected: true, first_post: true, ai_connected: true, voice_ready: true });
    renderWithProviders(<OnboardingPopover />);
    await waitFor(() => expect(mocks.setup).toHaveBeenCalled());
    expect(await screen.findByTestId("pill")).toBeInTheDocument();
    expect(mocks.flag).not.toHaveBeenCalled();
  });

  it("the connect step opens the connect dialog in place; the AI step its tab", async () => {
    mocks.setup.mockResolvedValue(NOTHING);
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    await userEvent.click(screen.getByTestId("onboarding-go-connect"));
    expect(screen.getByRole("dialog")).toHaveTextContent("Connect accounts");
    expect(screen.queryByTestId("onboarding-popover")).not.toBeInTheDocument();

    await openPanel();
    await userEvent.click(screen.getByTestId("onboarding-item-ai").querySelector("button")!);
    expect(mocks.push).toHaveBeenCalledWith(expect.stringContaining("/ai-apps"));
  });

  it("re-reads setup when the user comes back to the tab", async () => {
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    const before = mocks.setup.mock.calls.length;
    mocks.setup.mockResolvedValue({ ...NOTHING, account_connected: true, first_post: true });
    fireEvent.focus(window);
    await waitFor(() => expect(mocks.setup.mock.calls.length).toBeGreaterThan(before));
    await waitFor(() => expect(screen.getByTestId("onboarding-progress-text")).toHaveTextContent("2 of 4 done"));
  });

  it("never opens on its own", async () => {
    renderWithProviders(<OnboardingPopover />);
    await screen.findByTestId("pill");
    expect(screen.queryByTestId("onboarding-popover")).not.toBeInTheDocument();
  });
});

describe("gone once setup is finished", () => {
  it("start_setup_done hides it, and nothing is read", () => {
    mocks.user = verified({ start_setup_done: true, ...ALL_TRIED });
    renderWithProviders(<OnboardingPopover />);
    expect(screen.queryByRole("button", { name: "Open setup" })).not.toBeInTheDocument();
    expect(mocks.setup).not.toHaveBeenCalled();
  });

  it("three done and the style open: still there, one step left", async () => {
    mocks.setup.mockResolvedValue({ ...NOTHING, account_connected: true, first_post: true, ai_connected: true });
    renderWithProviders(<OnboardingPopover />);
    expect(await screen.findByTestId("pill")).toHaveAttribute("data-left", "1");
  });

  it("every step done or skipped hides it and records it finished", async () => {
    mocks.user = verified({ writing_style: "skipped", ...ALL_TRIED });
    mocks.setup.mockResolvedValue({ ...NOTHING, account_connected: true, first_post: true, ai_connected: true });
    renderWithProviders(<OnboardingPopover />);
    await waitFor(() => expect(mocks.setup).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Open setup" })).not.toBeInTheDocument();
    await waitFor(() => expect(mocks.flag).toHaveBeenCalledWith("start_setup_done"));
  });

  it("skipping the last open step finishes setup: the panel goes, a toast offers Undo", async () => {
    mocks.user = verified(ALL_TRIED);
    mocks.setup.mockResolvedValue({ ...NOTHING, account_connected: true, first_post: true, ai_connected: true });
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    await userEvent.click(screen.getByTestId("onboarding-skip-voice"));

    expect(mocks.skip).toHaveBeenCalledWith("writing_style");
    await waitFor(() => expect(screen.queryByTestId("pill")).not.toBeInTheDocument());
    const { toast } = await import("sonner");
    expect(toast.success).toHaveBeenCalledWith("Setup done", expect.objectContaining({ action: expect.objectContaining({ label: "Undo" }) }));
    // The finished flag waits out the Undo.
    expect(mocks.flag).not.toHaveBeenCalled();
  });
});

describe("Try Postory", () => {
  it("stays after setup while a step is open: numbered, a tried or made one struck, an open one opens Home with it", async () => {
    mocks.user = verified({ start_setup_done: true, [triedFlag("image")]: "2026-12-08T10:00:00Z" });
    const setup = { ...NOTHING, account_connected: true, first_post: true, studio_video_made: true };
    mocks.setup.mockResolvedValue(setup);
    // Done: the one tried, and each the user already made (a video; a first post is a scheduled one).
    const done = TRY_STEPS.filter((s) => s.id === "image" || s.made?.(setup));
    expect(done.map((s) => s.id)).toEqual(expect.arrayContaining(["image", "video", "schedule"]));
    renderWithProviders(<OnboardingPopover />);
    // The ring counts the tries once setup is done.
    expect(await screen.findByTestId("pill")).toHaveAttribute("data-left", String(TRY_STEPS.length - done.length));
    const panel = await openPanel();
    expect(panel).toHaveTextContent("Try what Postory can do");
    expect(panel).toHaveTextContent(`${done.length} of ${TRY_STEPS.length} tried`);
    expect(screen.queryByTestId("onboarding-hide-setup")).not.toBeInTheDocument();
    for (const step of done) expect(screen.getByTestId(`onboarding-try-${step.id}`)).toHaveAttribute("data-state", "done");
    // Grouped by chapter, each numbered with its own count.
    TRY_CHAPTERS.forEach((chapter, index) => {
      const steps = TRY_STEPS.filter((s) => s.chapter === chapter.id);
      const label = screen.getByTestId(`onboarding-try-chapter-${chapter.id}`);
      expect(label).toHaveTextContent(`${index + 1}. ${chapter.title.defaultMessage}`);
      expect(label).toHaveTextContent(`${steps.filter((s) => done.includes(s)).length}/${steps.length}`);
      for (const step of steps) expect(label).toContainElement(screen.getByTestId(`onboarding-try-${step.id}`));
    });
    const carousel = screen.getByTestId("onboarding-try-carousel");
    expect(carousel).toHaveAttribute("data-state", "open");
    fireEvent.click(carousel.querySelector("button")!);
    expect(mocks.push).toHaveBeenCalledWith("/app?try=carousel");
    expect(screen.queryByTestId("onboarding-popover")).not.toBeInTheDocument();
  });

  it("skips a step for good: its close key, the user refreshed", async () => {
    mocks.user = verified({ start_setup_done: true });
    mocks.flag.mockResolvedValue({});
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    await userEvent.click(screen.getByTestId("onboarding-try-skip-upscale"));
    expect(mocks.flag).toHaveBeenCalledWith("start_hidden_try_upscale");
    await waitFor(() => expect(mocks.refresh).toHaveBeenCalled());
  });

  it("lists them under setup while setup is open", async () => {
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    expect(screen.getByTestId("onboarding-try")).toBeInTheDocument();
    expect(screen.getByTestId("onboarding-hide-setup")).toBeInTheDocument();
  });
});

describe("Hide and Show setup", () => {
  it("hides the steps without asking, and the toast's Undo shows them again", async () => {
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    expect(screen.queryByTestId("onboarding-show-setup")).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId("onboarding-hide-setup"));

    expect(screen.queryByTestId("onboarding-popover")).not.toBeInTheDocument();
    await waitFor(() => expect(mocks.skipAll).toHaveBeenCalledTimes(1));
    const { toast } = await import("sonner");
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        "Setup steps hidden. Find them under “Setup” in the header.",
        expect.objectContaining({ action: expect.objectContaining({ label: "Undo" }) }),
      ),
    );
    fireToastAction(toast as unknown as Mock);
    await waitFor(() => expect(mocks.show).toHaveBeenCalledTimes(1));
  });

  it.each([{ skipped_all: true }, { start_hidden_setup: "2026-12-14T10:00:00Z" }])("brings hidden steps back from %j with Show setup, staying on the page", async (flags) => {
    mocks.user = verified(flags);
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    expect(screen.queryByTestId("onboarding-hide-setup")).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId("onboarding-show-setup"));

    await waitFor(() => expect(mocks.show).toHaveBeenCalledTimes(1));
    expect(mocks.refresh).toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByTestId("onboarding-popover")).not.toBeInTheDocument());
    expect(mocks.push).not.toHaveBeenCalled();
  });

  it("returns focus to the pill when Escape closes the panel", async () => {
    renderWithProviders(<OnboardingPopover />);
    await openPanel();
    screen.getByTestId("onboarding-hide-setup").focus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByTestId("onboarding-popover")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open setup" })).toHaveFocus();
  });
});

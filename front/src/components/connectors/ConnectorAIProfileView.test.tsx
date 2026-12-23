import { useState } from "react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen, waitFor } from "@/test/render";
import type {
  AccountSettingsResponse,
  AccountSettingsUpdate,
  ConnectorDetailResponse,
} from "@/types/connector";
import type { InstructionsSaveResult } from "@/components/settings/useInstructionsAutosave";

import { ConnectorAIProfileView } from "./ConnectorAIProfileView";

const refreshVoice = vi.fn();
vi.mock("@/services/connectors", () => ({
  refreshVoice: (...args: unknown[]) => refreshVoice(...args),
  getAccountSettings: vi.fn(),
}));

const PROFILE_TEXT = "Tone: dry and ironic\nCasing: all lowercase";

const SETTINGS: AccountSettingsResponse = {
  bio: null,
  enriched_bio: null,
  bio_override: null,
  bio_auto_enabled: true,
  writer_instructions: null,
  voice_matching_enabled: true,
  voice_profile: { tone: "dry and ironic" },
  voice_profile_text: PROFILE_TEXT,
  voice_profile_override: null,
  voice_profile_auto: true,
  voice_refreshed_at: "2026-11-21T12:32:00Z",
  voice_post_count: 40,
  voice_reply_count: 4,
  voice_ready: true,
  voice_min_posts: 10,
  voice_refresh_active: false,
  voice_refresh_price: 1,
};

function connector(platform: string): ConnectorDetailResponse {
  return {
    id: "conn-1",
    platform,
    platform_user_id: "u1",
    platform_username: "me",
    platform_avatar_url: null,
    last_posts: [],
    last_replies: [],
  } as unknown as ConnectorDetailResponse;
}

function view(platform: string, settings = SETTINGS, canRefreshVoice = true) {
  return (
    <ConnectorAIProfileView
      connector={connector(platform)}
      settings={settings}
      setSettings={vi.fn()}
      savingSection={null}
      onSave={vi.fn(async () => "saved" as const)}
      canRefreshVoice={canRefreshVoice}
      showIdentity={false}
    />
  );
}

describe("ConnectorAIProfileView: the writing profile", () => {

  it("under the post minimum the toggle is off and disabled, with the reason", () => {
    renderWithProviders(
      view("bluesky", { ...SETTINGS, voice_ready: false, voice_post_count: 3, voice_profile: null, voice_profile_text: "" }),
    );
    const toggle = screen.getByRole("switch", { name: "Fit drafts to this channel's past posts" });
    expect(toggle).not.toBeChecked();
    expect(toggle).toBeDisabled();
    expect(screen.getByTestId("voice-needs-posts")).toHaveTextContent(
      /^Needs at least 10 posts to build a writing profile — 3 so far\.$/,
    );
    expect(screen.getByTestId("voice-refresh")).toBeDisabled();
  });

  it("heads a channel with no handle by its name, never a lone @", () => {
    const channel = { ...connector("telegram"), platform_username: null, platform_display_name: "Tea news" } as unknown as ConnectorDetailResponse;
    renderWithProviders(<ConnectorAIProfileView connector={channel} settings={SETTINGS} setSettings={vi.fn()} savingSection={null}
      onSave={vi.fn(async () => "saved" as const)} canRefreshVoice showIdentity />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Tea news$/);
  });

  it("a read-only view has no Refresh writing profile", () => {
    renderWithProviders(view("x", SETTINGS, false));
    expect(screen.queryByTestId("voice-refresh")).toBeNull();
  });

  it("the user's edit is shown instead of the built text, with Restore automatic", () => {
    renderWithProviders(
      view("x", { ...SETTINGS, voice_profile_auto: false, voice_profile_override: "short and loud" }),
    );
    expect(screen.getByTestId("voice-profile-text")).toHaveTextContent(/^short and loud$/);
    expect(screen.getByRole("button", { name: "Restore automatic" })).toBeInTheDocument();
  });

  it("Refresh writing profile starts the paid run once and shows it running", async () => {
    refreshVoice.mockResolvedValueOnce({ run_id: "r1", status: "pending" });
    const user = userEvent.setup();
    renderWithProviders(view("x"));
    await user.click(screen.getByTestId("voice-refresh"));
    expect(refreshVoice).toHaveBeenCalledExactlyOnceWith("conn-1");
    expect(await screen.findByText("Updating writing profile…")).toBeInTheDocument();
    expect(screen.getByTestId("voice-refresh")).toBeDisabled();
  });
});

type OnSave = (
  sectionKey: string,
  update: AccountSettingsUpdate,
  options?: { auto?: boolean },
) => Promise<InstructionsSaveResult>;

/** The page's state around the view, so typing reaches it. */
function Harness({ onSave, initial = SETTINGS }: { onSave: OnSave; initial?: AccountSettingsResponse }) {
  const [settings, setSettings] = useState<AccountSettingsResponse | null>(initial);
  if (!settings) return null;
  return (
    <ConnectorAIProfileView
      connector={connector("x")}
      settings={settings}
      setSettings={setSettings}
      savingSection={null}
      onSave={onSave}
      showIdentity={false}
    />
  );
}

describe("ConnectorAIProfileView saves without its Save button", () => {
  it("Writer Instructions typed and left are saved as an automatic save, shown quietly", async () => {
    const onSave = vi.fn<OnSave>(async () => "saved");
    const user = userEvent.setup();
    renderWithProviders(<Harness onSave={onSave} />);

    const writer = screen.getByPlaceholderText(/Always include a call to action/);
    await user.type(writer, "end every post with #test");
    expect(onSave).not.toHaveBeenCalled();
    await user.click(document.body);

    expect(onSave).toHaveBeenCalledExactlyOnceWith(
      "writer_instructions",
      { writer_instructions: "end every post with #test" },
      { auto: true },
    );
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(writer).toHaveAttribute("maxLength", "2000");
  });

  it("turning Auto-detect off saves the seeded override at once; typing in it saves on blur", async () => {
    const onSave = vi.fn<OnSave>(async () => "saved");
    const user = userEvent.setup();
    renderWithProviders(<Harness onSave={onSave} initial={{ ...SETTINGS, bio: "auto bio" }} />);

    await user.click(screen.getByRole("switch", { name: "Auto-detect" }));
    expect(onSave).toHaveBeenLastCalledWith(
      "bio",
      { bio_auto_enabled: false, bio_override: "auto bio" },
      { auto: true },
    );

    const about = screen.getByDisplayValue("auto bio");
    await user.type(about, ", edited");
    await user.click(document.body);
    await waitFor(() =>
      expect(onSave).toHaveBeenLastCalledWith(
        "bio",
        { bio_auto_enabled: false, bio_override: "auto bio, edited" },
        { auto: true },
      ),
    );
  });

  it("a stored text over the cap shows its count and is not sent until shortened", async () => {
    const onSave = vi.fn<OnSave>(async () => "saved");
    const user = userEvent.setup();
    renderWithProviders(
      <Harness onSave={onSave} initial={{ ...SETTINGS, writer_instructions: "x".repeat(2003) }} />,
    );

    expect(screen.getByTestId("instructions-counter")).toHaveTextContent(/^2,003 \/ 2,000$/);
    await user.click(screen.getAllByRole("button", { name: "Save" })[1]);
    expect(await screen.findByText("Not saved: keep it to 2,000 characters.")).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
  });

  it("a failed automatic save says so and keeps the text", async () => {
    const onSave = vi.fn<OnSave>(async () => "failed");
    const user = userEvent.setup();
    renderWithProviders(<Harness onSave={onSave} />);

    const writer = screen.getByPlaceholderText(/Always include a call to action/);
    await user.type(writer, "keep me");
    await user.click(document.body);

    expect(
      await screen.findByText("Not saved. Your text is still here; press Save to try again."),
    ).toBeInTheDocument();
    expect(writer).toHaveValue("keep me");
  });
});

describe("ConnectorAIProfileView: About you where nothing can be detected", () => {
  it("has no Auto-detect: the bio is typed and saved as the user's own", async () => {
    const onSave = vi.fn<OnSave>(async () => "saved");
    const user = userEvent.setup();
    renderWithProviders(
      <Harness
        onSave={onSave}
        initial={{ ...SETTINGS, voice_buildable: false, voice_profile: null, voice_profile_text: "", voice_post_count: 0 }}
      />,
    );
    expect(screen.queryByRole("switch", { name: "Auto-detect" })).toBeNull();
    expect(screen.queryByTestId("voice-refresh")).toBeNull();

    await user.type(screen.getByPlaceholderText("Enter bio..."), "Founder of a bakery.");
    await user.click(document.body);

    expect(onSave).toHaveBeenCalledExactlyOnceWith(
      "bio",
      { bio_auto_enabled: false, bio_override: "Founder of a bakery." },
      { auto: true },
    );
  });
});

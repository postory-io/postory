import { useState } from "react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import { renderWithProviders, screen, within } from "@/test/render";
import type { AccountSettingsResponse } from "@/types/connector";

import { VoiceProfileCard } from "./VoiceProfileCard";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const refreshVoice = vi.fn();
const getAccountSettings = vi.fn();
vi.mock("@/services/connectors", () => ({
  refreshVoice: (...args: unknown[]) => refreshVoice(...args),
  getAccountSettings: (...args: unknown[]) => getAccountSettings(...args),
}));

/** The shape `voice_profile.build_voice_profile` stores. */
const PROFILE = {
  tone: "dry and ironic",
  punctuation: "few commas",
  casing: "all lowercase",
  length: "one line",
  emoji: "none",
  hashtags: "never",
  phrases: ["ok so", "anyway"],
  examples: ["shipped it.\nnow sleep"],
  counters: { avg_length: 74.4, pct_with_emoji: 0.04, pct_with_hashtag: 0, pct_all_caps: 0.1 },
  sample_size: 50,
};

const SETTINGS: AccountSettingsResponse = {
  bio: null,
  enriched_bio: null,
  bio_override: null,
  bio_auto_enabled: true,
  writer_instructions: null,
  voice_matching_enabled: true,
  voice_profile: PROFILE,
  voice_profile_text: "Tone: dry and ironic\nCasing: all lowercase",
  voice_profile_override: null,
  voice_profile_auto: true,
  voice_refreshed_at: "2026-11-21T12:32:00Z",
  voice_post_count: 40,
  voice_reply_count: 4,
  voice_ready: true,
  voice_min_posts: 10,
  voice_refresh_active: false,
  voice_refresh_price: 1,
  data_refresh_active: false,
};

function Card({ initial = SETTINGS }: { initial?: AccountSettingsResponse }) {
  const [settings, setSettings] = useState<AccountSettingsResponse | null>(initial);
  if (!settings) return null;
  return (
    <VoiceProfileCard
      connectionId="conn-1"
      settings={settings}
      setSettings={setSettings}
      onSave={vi.fn(async () => "saved")}
      canRefresh
    />
  );
}

describe("VoiceProfileCard: the profile from its structured fields", () => {
  it("draws each field, the measured line, the phrases and the examples in English", () => {
    renderWithProviders(<Card />);
    const body = screen.getByTestId("voice-profile-text");
    expect(within(body).getByText("Tone:")).toBeInTheDocument();
    expect(within(body).getByText("dry and ironic")).toBeInTheDocument();
    expect(screen.getByTestId("voice-measured")).toHaveTextContent(
      /^Measured over 50 posts: about 74 characters per post, emoji in 4% of posts, hashtags in 0%, ALL CAPS in 10%\.$/,
    );
    expect(within(body).getByText("Typical phrases")).toBeInTheDocument();
    expect(within(body).getByText("anyway")).toBeInTheDocument();
    expect(within(body).getByText("Example posts")).toBeInTheDocument();
  });

  it("shows the user's edit as its text, not the built profile", () => {
    renderWithProviders(
      <Card initial={{ ...SETTINGS, voice_profile_auto: false, voice_profile_override: "short and loud" }} />,
    );
    expect(screen.getByTestId("voice-profile-text")).toHaveTextContent(/^short and loud$/);
    expect(screen.queryByTestId("voice-measured")).toBeNull();
  });
});

describe("VoiceProfileCard: Refresh writing profile while channel data refreshes", () => {
  it("a 409 refresh_active says why and holds the button", async () => {
    refreshVoice.mockRejectedValueOnce(
      new ApiError(409, { code: "refresh_active", message: "This account's data is refreshing." }),
    );
    getAccountSettings.mockResolvedValue({ ...SETTINGS, data_refresh_active: true });
    const { toast } = await import("sonner");
    const user = userEvent.setup();
    renderWithProviders(<Card />);

    await user.click(screen.getByTestId("voice-refresh"));

    expect(toast.error).toHaveBeenCalledWith("Channel data is refreshing right now — try again in a minute.");
    expect(screen.getByTestId("voice-refresh")).toBeDisabled();
    expect(screen.getByTestId("voice-data-refreshing")).toHaveTextContent(/^Channel data is refreshing…$/);
  });

  it("is disabled from the start when the settings say a data refresh runs", () => {
    renderWithProviders(<Card initial={{ ...SETTINGS, data_refresh_active: true }} />);
    expect(screen.getByTestId("voice-refresh")).toBeDisabled();
  });
});

describe("VoiceProfileCard: a network Postory reads no posts from", () => {
  const LINKEDIN: AccountSettingsResponse = {
    ...SETTINGS,
    voice_buildable: false,
    voice_profile: null,
    voice_profile_text: "",
    voice_refreshed_at: null,
    voice_post_count: 0,
    voice_reply_count: 0,
    voice_ready: false,
  };

  it("offers no refresh and no posts count; the user writes the profile and the switch then works", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Card initial={LINKEDIN} />);
    expect(screen.queryByTestId("voice-refresh")).toBeNull();
    expect(screen.queryByTestId("voice-needs-posts")).toBeNull();
    const toggle = screen.getByRole("switch");
    expect(toggle).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Write" }));
    await user.type(screen.getByRole("textbox"), "Short and plain.");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(screen.getByTestId("voice-profile-text")).toHaveTextContent(/^Short and plain\.$/);
    expect(toggle).toBeEnabled();
    expect(toggle).toBeChecked();
    expect(screen.queryByRole("button", { name: /Restore automatic/ })).toBeNull();
  });
});

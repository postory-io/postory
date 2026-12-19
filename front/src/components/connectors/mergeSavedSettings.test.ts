import { describe, expect, it } from "vitest";

import type { AccountSettingsResponse } from "@/types/connector";

import { mergeSavedSettings } from "./mergeSavedSettings";

const LOADED: AccountSettingsResponse = {
  bio: "bio",
  enriched_bio: null,
  bio_override: "typed",
  bio_auto_enabled: false,
  writer_instructions: "old",
  voice_matching_enabled: true,
  voice_profile: null,
  voice_profile_text: "Tone: dry",
  voice_profile_override: null,
  voice_profile_auto: true,
  voice_refreshed_at: null,
  voice_post_count: 40,
  voice_reply_count: 4,
  voice_ready: true,
  voice_min_posts: 10,
  voice_refresh_active: false,
  voice_refresh_price: 1,
};

describe("mergeSavedSettings", () => {
  it("takes the saved field and keeps the fields the save did not send", () => {
    const current = { ...LOADED, writer_instructions: "new" };
    const saved = { ...LOADED, writer_instructions: "new", voice_post_count: 0, voice_reply_count: 0 };

    expect(mergeSavedSettings(current, { writer_instructions: "new" }, saved)).toEqual(current);
  });

  it("keeps text typed while the save was out", () => {
    const current = { ...LOADED, writer_instructions: "newer", bio_override: "typing on" };
    const saved = { ...LOADED, writer_instructions: "new" };

    const merged = mergeSavedSettings(current, { writer_instructions: "new" }, saved);
    expect(merged.writer_instructions).toBe("newer");
    expect(merged.bio_override).toBe("typing on");
  });
});

/**
 * `/api/references` with and without the local subscription sections.
 * Without them (production, and local with the mode off) the parsed catalogue is the
 * very object it was before sections existed.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";

import { fetchReferences } from "./references";

const gemini = { id: 1, name: "Gemini", slug: "gemini", description: null, version: null, is_disabled: false, order: 1 };
const legacy = { id: 2, name: "Legacy", slug: "legacy", description: null, version: "1", is_disabled: true, order: 2 };
const today = {
  ai_models: [gemini, legacy],
  modes: [{ id: 1, name: "Auto", slug: "auto", description: null, order: 1, admin_only: false }],
  post_types: [],
  social_media_platforms: [],
  translations: [],
  default_model_slug: "gemini",
};
// The parse as it was before sections (services/references.ts at).
const parsedToday = {
  aiModels: [{ ...gemini, isDisabled: false }, { ...legacy, isDisabled: true }],
  modes: [{ id: 1, name: "Auto", slug: "auto", description: null, order: 1, admin_only: false, adminOnly: false }],
  postTypes: [],
  socialMediaPlatforms: [],
  translations: [],
  defaultModelSlug: "gemini",
};

function serve(body: object) {
  server.use(http.get(api("/api/references"), () => HttpResponse.json(body)));
}

describe("fetchReferences", () => {
  it("parses today's payload exactly as before: no section, no model sections", async () => {
    serve(today);
    expect(await fetchReferences()).toStrictEqual(parsedToday);
  });

  it("reads null sections and an empty section list as none", async () => {
    serve({ ...today, ai_models: today.ai_models.map((m) => ({ ...m, section: null })), model_sections: [] });
    expect(await fetchReferences()).toStrictEqual(parsedToday);
  });

  it("gives each subscription row its section and readiness, and the sections in order", async () => {
    serve({
      ...today,
      ai_models: [
        { ...gemini, section: null },
        { id: -1, name: "Claude Sonnet 5.6 (subscription)", menu_name: "Claude Sonnet 5.6", slug: "claude-subscription-sonnet", description: "Sonnet writes", version: null, is_disabled: false, order: 100, section: "claude" },
        { id: -2, name: "Codex", slug: "codex-subscription", description: null, version: null, is_disabled: false, order: 101, section: "codex" },
      ],
      model_sections: [
        { key: "claude", title: "Claude subscription", state: "ready", message: null, resets_at: null },
        { key: "codex", title: "Codex subscription", state: "logged_out", message: "Not logged in.", resets_at: null },
        { key: "ollama", title: "Ollama", state: "ready", message: null, resets_at: null, transport: "ollama" },
      ],
      default_model_slug: "claude-subscription",
    });

    const refs = await fetchReferences();

    expect(refs.aiModels[0]).toStrictEqual({ ...gemini, isDisabled: false });
    expect(refs.aiModels[1]).toMatchObject({
      slug: "claude-subscription-sonnet", name: "Claude Sonnet 5.6 (subscription)", menuName: "Claude Sonnet 5.6",
      section: "claude", sectionReady: true, isDisabled: false,
    });
    expect(refs.aiModels[1]).not.toHaveProperty("menu_name");
    // A row with no menu name (a back before) is named in its menu by its name.
    expect(refs.aiModels[2]).toMatchObject({ slug: "codex-subscription", menuName: "Codex", section: "codex", sectionReady: false });
    // A section with no transport (a back before) is the bridge's.
    expect(refs.modelSections).toStrictEqual([
      { key: "claude", title: "Claude subscription", state: "ready", message: null, resetsAt: null, transport: "bridge" },
      { key: "codex", title: "Codex subscription", state: "logged_out", message: "Not logged in.", resetsAt: null, transport: "bridge" },
      { key: "ollama", title: "Ollama", state: "ready", message: null, resetsAt: null, transport: "ollama" },
    ]);
    expect(refs.defaultModelSlug).toBe("claude-subscription");
  });
});

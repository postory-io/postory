/** A setting changed from a chat turn: the receipt card the server sends
 * (`settings_change`) — what changed, Undo, "Open in Settings" — and its undone state. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ELEMENTS_CHANGED_EVENT } from "@/hooks/useElements";
import { SKILLS_CHANGED_EVENT } from "@/hooks/useSkills";
import enMessages from "@/locales/en.json";
import { transformActionCards, type BackendActionCard } from "@/services/actionCards";
import type { ActionCard } from "@/types/session";

import { SettingsChangeCard, settingsHref } from "./SettingsChangeCard";

afterEach(cleanup);

function card(setting: Record<string, unknown>): ActionCard {
  return transformActionCards([{ kind: "settings_change", offer_id: "o1", setting } as BackendActionCard])![0];
}

function mount(c: ActionCard, onUndo = vi.fn()) {
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <SettingsChangeCard card={c} onUndo={onUndo} />
    </IntlProvider>,
  );
  return onUndo;
}

describe("SettingsChangeCard", () => {
  it("an account's posting times and page fields show before and now, and open the account's page", () => {
    const times = card({ what: "posting_times", connection_id: "c1", account: "X @me",
      before_text: "Mon–Fri 09:00 (Postory's defaults) — off", after_text: "Mon–Fri 09:00, 18:00 — on" });
    mount(times);
    expect(screen.getByText("Posting times updated · X @me")).toBeTruthy();
    expect(screen.getByText("Mon–Fri 09:00, 18:00 — on")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
    expect(settingsHref(times.setting!)).toBe("/accounts/c1");
    cleanup();
    const language = card({ what: "instructions", section: "posting_language", connection_id: "c1", account: "X @me",
      before_text: "English", after_text: "Ukrainian" });
    mount(language);
    expect(screen.getByText("Posting language updated · X @me")).toBeTruthy();
    expect(screen.getByText("Ukrainian")).toBeTruthy();
    expect(settingsHref(language.setting!)).toBe("/accounts/c1");
    cleanup();
    mount(card({ what: "instructions", section: "bio", connection_id: "c1", account: "X @me", before_text: "", after_text: "Coffee nerd." }));
    expect(screen.getByText("Bio updated · X @me")).toBeTruthy();
  });

  it("shows the instructions before and now, and Undo sends its card", () => {
    const c = card({ what: "instructions", section: "writer", before_text: "Short lines.", after_text: "Short lines.\nNo hashtags." });
    const onUndo = mount(c);
    expect(screen.getByText("AI instructions for posts saved")).toBeTruthy();
    expect(screen.getByText("Short lines.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(onUndo).toHaveBeenCalledWith(c);
    expect(screen.getByRole("link", { name: /Open in Settings/ }).getAttribute("href")).toBe("/settings/ai-instructions");
  });

  it("names a new skill by its slug and links to the skills page", () => {
    const skill = { id: "s1", slug: "hook-first", name: "Hook first", description: "Open with the hook", instructions: "Start with the hook.", kind: "writing", always: false };
    const c = card({ what: "skill", skill_before: null, skill_after: skill });
    mount(c);
    expect(screen.getByText("Skill saved · Hook first")).toBeTruthy();
    expect(screen.getByText("/hook-first")).toBeTruthy();
    expect(settingsHref(c.setting!)).toBe("/settings/skills");
  });

  it("an element saved, changed and deleted: its text, its images, the kit's page, and every `$` menu re-read", () => {
    const changed = vi.fn();
    window.addEventListener(ELEMENTS_CHANGED_EVENT, changed);
    const item = { id: "b1", slug: "logo", name: "Logo", text: "Our green leaf", asset_ids: ["a1", "a2"] };
    const saved = card({ what: "element", element_before: null, element_after: item });
    mount(saved);
    expect(screen.getByText("Saved to your elements · Logo")).toBeTruthy();
    expect(screen.getByText("@logo")).toBeTruthy();
    expect(screen.getByText("Our green leaf")).toBeTruthy();
    expect(screen.getByText("2 images")).toBeTruthy();
    expect(settingsHref(saved.setting!)).toBe("/settings/elements");
    expect(changed).toHaveBeenCalledTimes(1);
    cleanup();
    mount(card({ what: "element", element_before: { ...item, text: "" }, element_after: { ...item, text: "", asset_ids: ["a1"] } }));
    expect(screen.getByText("Element updated · Logo")).toBeTruthy();
    expect(screen.getByText("1 image")).toBeTruthy();
    cleanup();
    mount(card({ what: "element", element_before: item, element_after: null }));
    expect(screen.getByText("Deleted from your elements · Logo")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
    window.removeEventListener(ELEMENTS_CHANGED_EVENT, changed);
  });

  it("a voice saved from an MP3 says its voice sample, not an image", () => {
    const voice = { id: "v1", slug: "maya-voice", name: "Maya voice", category: "voice", text: "warm, low", asset_ids: ["a1"] };
    mount(card({ what: "element", element_before: null, element_after: voice }));
    expect(screen.getByText("1 voice sample")).toBeTruthy();
    expect(screen.getByText("Voice")).toBeTruthy();
    expect(screen.queryByText("1 image")).toBeNull();
  });

  it("a skill turned off or made always says so", () => {
    const skill = { id: "s1", slug: "punchy", name: "Punchy", description: "d", instructions: "Be punchy.", kind: "general", always: false, enabled: true, cover_asset_id: null };
    mount(card({ what: "skill", skill_before: skill, skill_after: { ...skill, enabled: false } }));
    expect(screen.getByText("Turned off")).toBeTruthy();
    cleanup();
    mount(card({ what: "skill", skill_before: skill, skill_after: { ...skill, always: true } }));
    expect(screen.getByText("Always applies to its type of work")).toBeTruthy();
    cleanup();
    // A card from before has no enabled: no state row.
    mount(card({ what: "skill", skill_before: { ...skill, enabled: null }, skill_after: { ...skill, instructions: "Two." } }));
    expect(screen.queryByText("Turned off")).toBeNull();
    expect(screen.queryByText("Turned on")).toBeNull();
  });

  it("a skill's cover set, removed, and changed with its text", () => {
    const skill = { id: "s1", slug: "punchy", name: "Punchy", description: "d", instructions: "Be punchy.", kind: "general", always: false, enabled: true, cover_asset_id: null };
    const c = card({ what: "skill", skill_before: skill, skill_after: { ...skill, cover_asset_id: "a1" } });
    const onUndo = mount(c);
    expect(screen.getByText("Skill cover updated · Punchy")).toBeTruthy();
    expect(screen.queryByText("Be punchy.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(onUndo).toHaveBeenCalledWith(c);
    cleanup();
    mount(card({ what: "skill", skill_before: { ...skill, cover_asset_id: "a1" }, skill_after: { ...skill, cover_asset_id: "a2" } }));
    expect(screen.getByText("Skill cover updated · Punchy")).toBeTruthy();
    cleanup();
    mount(card({ what: "skill", skill_before: { ...skill, cover_asset_id: "a1" }, skill_after: skill }));
    expect(screen.getByText("Skill cover removed · Punchy")).toBeTruthy();
    cleanup();
    mount(card({ what: "skill", skill_before: skill, skill_after: { ...skill, enabled: false, cover_asset_id: "a1" } }));
    expect(screen.getByText("Skill updated · Punchy")).toBeTruthy();
    expect(screen.getByText("New picture")).toBeTruthy();
    cleanup();
    // A card from before covers were kept, on both sides: no cover row.
    const old = { id: "s1", slug: "punchy", name: "Punchy", description: "d", instructions: "i", kind: "general", always: false };
    mount(card({ what: "skill", skill_before: old, skill_after: { ...old, instructions: "j" } }));
    expect(screen.getByText("Skill updated · Punchy")).toBeTruthy();
    expect(screen.queryByText("Cover")).toBeNull();
  });

  it("a section emptied reads cleared; the chat section takes Settings' name", () => {
    mount(card({ what: "instructions", section: "writer", before_text: "No hashtags.", after_text: "" }));
    expect(screen.getByText("AI instructions for posts cleared")).toBeTruthy();
    cleanup();
    mount(card({ what: "instructions", section: "assistant", before_text: "", after_text: "Answer in short lines." }));
    expect(screen.getByText("Assistant Instructions saved")).toBeTruthy();
    cleanup();
    mount(card({ what: "instructions", section: "writer", before_text: "Lowercase.\nNo hashtags.", after_text: "Lowercase." }));
    expect(screen.getByText("Removed from AI instructions for posts")).toBeTruthy();
    cleanup();
    mount(card({ what: "instructions", section: "account", account: "X @me", before_text: "End with A.", after_text: "End with B." }));
    expect(screen.getByText("AI instructions updated · X @me")).toBeTruthy();
  });

  it("a skill card tells the `/` menus to read the skills again (QA: no reload)", () => {
    const heard = vi.fn();
    window.addEventListener(SKILLS_CHANGED_EVENT, heard);
    const skill = { id: "s1", slug: "punchy", name: "Punchy", description: "d", instructions: "i", kind: "writing", always: false };
    mount(card({ what: "skill", skill_before: null, skill_after: skill }));
    expect(heard).toHaveBeenCalledTimes(1);
    cleanup();
    mount(card({ what: "instructions", section: "writer", before_text: "", after_text: "x" }));
    expect(heard).toHaveBeenCalledTimes(1);
    window.removeEventListener(SKILLS_CHANGED_EVENT, heard);
  });

  it("an undone change reads Undone, with no Undo and no rows", () => {
    mount(card({ what: "voice", connection_id: "acc1", account: "X @me", before_on: true, after_on: false, undone: true }));
    expect(screen.getByText("Undone")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    expect(screen.getByRole("link", { name: /Open in Settings/ }).getAttribute("href")).toBe("/accounts/acc1");
  });
  it("a media library change names it, opens the Media page, and has Undo only where it can come back", () => {
    const renamed = card({ what: "media", media_op: "folder_renamed", name: "Launch 2026", undoable: true,
      before_text: "Launch", after_text: "Launch 2026" });
    mount(renamed);
    expect(screen.getByText("Folder renamed · Launch 2026")).toBeTruthy();
    expect(screen.getByText("Launch")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open Media" }).getAttribute("href")).toBe("/media-library");
    cleanup();
    const deleted = card({ what: "media", media_op: "folder_deleted", name: "Old", undoable: false,
      after_text: "3 files moved to General" });
    mount(deleted);
    expect(screen.getByText("Folder deleted · Old")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    cleanup();
    const settings = card({ what: "media", media_op: "settings", name: "", undoable: true,
      before_text: "Delete library files: after 30 days", after_text: "Delete library files: after 90 days" });
    mount(settings);
    expect(screen.getByText("Media settings updated")).toBeTruthy();
    expect(settingsHref(settings.setting!)).toBe("/media-library?settings=1");
  });
});

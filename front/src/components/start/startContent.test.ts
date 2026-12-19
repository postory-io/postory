import { statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";

import { AGENT_TASKS } from "./gallery/agentTasks";
import type { BlockCta } from "./band/board";
import { CATALOG, GOOGLE_CONNECT, PANEL_TASKS, VERIFY_ITEM } from "./band/catalog";
import { STEP_TEXT } from "./band/setupSteps";
import { GALLERY_PLATFORMS, GALLERY_POSTS } from "./gallery/galleryData";

const EN = en as Record<string, string>;
const PUBLIC = join(__dirname, "../../../public");

/** A descriptor's key is in en, its inline default equal to it (English only for now, no uk key). */
function inEn(descriptor: { id?: string; defaultMessage?: unknown }) {
  const id = String(descriptor.id);
  expect(EN[id], id).toBe(descriptor.defaultMessage);
}

describe("the start page's content", () => {
  it("gives every board item its title, line and button in en, and a real day it went live", () => {
    const words = (cta: BlockCta | null) =>
      !cta ? [] : cta.kind === "prompt" ? [cta.prompt, ...(cta.label ? [cta.label] : [])] : [cta.label];
    for (const list of [CATALOG, [VERIFY_ITEM]]) {
      expect(new Set(list.map((c) => c.id)).size).toBe(list.length);
      for (const c of list) {
        const eyebrow = "eyebrow" in c && c.eyebrow ? [c.eyebrow] : [];
        const tileLine = c.tileLine ? [c.tileLine] : [];
        [c.title, c.line, ...tileLine, ...eyebrow, ...words(c.cta)].forEach(inEn);
        // A selected placeholder (the plan's topic) is in its prompt word for word.
        if (c.cta.kind === "prompt" && c.cta.select && c.cta.select !== "link") {
          inEn(c.cta.select);
          const [prompt, part] = [String(c.cta.prompt.id), String(c.cta.select.id)];
          expect(EN[prompt], c.id).toContain(EN[part]);
        }
      }
    }
    for (const step of Object.values(STEP_TEXT)) [step.title, step.line, step.short].forEach(inEn);
    [GOOGLE_CONNECT.title, GOOGLE_CONNECT.line].forEach(inEn);
    expect(new Set(PANEL_TASKS.map((t) => t.id)).size).toBe(PANEL_TASKS.length);
    for (const t of PANEL_TASKS) {
      inEn(t.title);
      expect(AGENT_TASKS.some((a) => a.id === t.id), t.id).toBe(true);
    }
    for (const i of CATALOG) {
      // A prompt item can be a cell of "Ask the agent": it brings its art, a photo we ship.
      if (i.block === "try-this" && i.cta.kind === "prompt") expect(i.art, i.id).toBeTruthy();
      if (i.art && "photo" in i.art) expect(statSync(join(PUBLIC, i.art.photo)).size, i.id).toBeGreaterThan(0);
      if (i.addedAt) expect(i.addedAt, i.id).toMatch(/^\d{4}-\d{2}-\d{2}$/);
      if (i.pinUntil) expect(Number.isNaN(Date.parse(i.pinUntil)), i.id).toBe(false);
    }
  });

  it("draws examples for every main network, an accent on Instagram and TikTok, X, Threads and Bluesky still the most", () => {
    expect(GALLERY_PLATFORMS).toEqual(["x", "threads", "bluesky", "linkedin", "instagram", "facebook", "tiktok"]);
    const counts = Object.fromEntries(GALLERY_PLATFORMS.map((p) => [p, GALLERY_POSTS.filter((g) => g.platform === p).length]));
    for (const p of GALLERY_PLATFORMS) expect(counts[p], p).toBeGreaterThan(0);
    for (const accent of ["instagram", "tiktok"]) expect(counts[accent]).toBeGreaterThan(counts.facebook);
    // Instagram's carousel (g28) is its one post more than Bluesky's.
    for (const main of ["x", "threads", "bluesky"]) expect(counts[main], main).toBeGreaterThanOrEqual(counts.instagram - 1);
  });

  it("gives every example and agent task its prompt in en, unique ids, and fills both post tabs", () => {
    const ids = [...GALLERY_POSTS.map((g) => g.id), ...AGENT_TASKS.map((a) => a.id)];
    expect(new Set(ids).size).toBe(ids.length);
    for (const g of GALLERY_POSTS) [g.text, g.prompt, ...(g.link ? [g.link.title] : [])].forEach(inEn);
    for (const a of AGENT_TASKS) inEn(a.prompt);
    expect(GALLERY_POSTS.filter((g) => g.category === "text").length).toBeGreaterThanOrEqual(6);
    expect(GALLERY_POSTS.filter((g) => g.category === "media").length).toBeGreaterThanOrEqual(6);
    // A media post carries a picture or a carousel's slides; a text post at most a link preview or its video's frame.
    for (const g of GALLERY_POSTS) {
      if (g.category === "media") expect(g.image ?? g.slides?.[0], g.id).toBeTruthy();
      else expect(!g.image || g.kind === "link", g.id).toBe(true);
    }
  });

  it("ships every picture it shows, as webp of at most 60 KB", () => {
    const srcs = new Set(GALLERY_POSTS.flatMap((g) => [g.image?.src, g.video?.thumb.src].filter(Boolean) as string[]));
    expect(srcs.size).toBeGreaterThanOrEqual(10);
    for (const src of srcs) {
      expect(src).toMatch(/^\/images\/app\/showcase\/[a-z-]+\.webp$/);
      expect(statSync(join(PUBLIC, src)).size, src).toBeLessThanOrEqual(60_000);
    }
  });
});

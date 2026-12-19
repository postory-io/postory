import { statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";

import {
  examplesFor,
  isTryStep,
  triedFlag,
  triedSteps,
  tryChapters,
  tryProgress,
  tryState,
  TRY_CHAPTERS,
  TRY_STEPS,
  type TryStep,
} from "./trySteps";

const PUBLIC = join(__dirname, "../../../../public");
const facts = (over: Partial<Parameters<typeof tryState>[1]> = {}) => ({ tried: new Set<string>(), hidden: new Map(), setup: null, ...over });
const ids = (steps: TryStep[]) => steps.map((s) => s.id);

describe("Try Postory steps", () => {
  it("is done once sent or already made, skipped once closed, open otherwise", () => {
    const video = TRY_STEPS.find((s) => s.id === "video")!;
    expect(tryState(video, facts())).toBe("open");
    expect(tryState(video, facts({ tried: new Set(["video"]) }))).toBe("done");
    expect(tryState(video, facts({ hidden: new Map([[video.dismissKey, null]]) }))).toBe("skipped");
    // Made before (a fact of the setup read) counts as tried, over a close too.
    const made = { studio_video_made: true } as unknown as Parameters<typeof tryState>[1]["setup"];
    expect(tryState(video, facts({ setup: made, hidden: new Map([[video.dismissKey, null]]) }))).toBe("done");
  });

  it("counts only tried steps, excludes skips and keeps the open ones in order; none open, nothing to show", () => {
    const progress = tryProgress(facts({ tried: new Set(["image"]), hidden: new Map([["try_video", null]]) }));
    expect(progress.done).toBe(1);
    expect(progress.total).toBe(TRY_STEPS.length - 1);
    expect(ids(progress.open)).toEqual(TRY_STEPS.map((s) => s.id).filter((id) => id !== "image" && id !== "video"));
    const all = tryProgress(facts({ tried: new Set(TRY_STEPS.map((s) => s.id)) }));
    expect(all.open).toEqual([]);
    expect(tryProgress(facts(), []).total).toBe(0);
  });

  it("leads with three different outcomes and shows every remaining example once", () => {
    const { open } = tryProgress(facts());
    const all = ids(examplesFor(open, "all"));
    expect(all.slice(0, 3)).toEqual(["posts", "carousel", "character"]);
    expect(all.toSorted()).toEqual(ids(open).toSorted());
    const partial = tryProgress(facts({ tried: new Set(["posts"]), hidden: new Map([["try_image", null]]) }));
    expect(ids(examplesFor(partial.open, "all")).slice(0, 3)).toEqual(["carousel", "character", "youtube"]);
    expect(ids(examplesFor(partial.open, "visuals"))).toEqual(["thumbnail", "carousel"]);
    const setup = tryChapters(partial);
    expect(setup.flatMap((c) => c.rows)).toEqual(partial.steps);
    expect(setup.find((c) => c.chapter.id === "visuals")).toMatchObject({ done: 0, total: 2 });
  });

  it("reads and writes its flag, one the server accepts", () => {
    expect(triedFlag("upscale")).toBe("start_tried_upscale");
    expect(triedFlag("upscale")).toMatch(/^start_(hidden|seen|tried)_[a-z0-9_]{1,40}$/);
    expect([...triedSteps({ start_tried_upscale: "2026-12-08T10:00:00Z", start_tried_nope: true })]).toEqual(["upscale"]);
    expect(isTryStep("upscale")).toBe(true);
    expect(isTryStep("plan")).toBe(true);
    expect(isTryStep("ideas")).toBe(false);
  });

  it("names every chapter in en", () => {
    const messages = en as Record<string, string>;
    for (const { title } of TRY_CHAPTERS) expect(messages[title.id as string]).toBe(title.defaultMessage);
  });

  it("ships every file a step draws or attaches, its words in en, one close key each", () => {
    const messages = en as Record<string, string>;
    expect(new Set(TRY_STEPS.map((s) => s.dismissKey)).size).toBe(TRY_STEPS.length);
    for (const step of TRY_STEPS) {
      for (const m of [step.title, step.line, step.prompt, step.select].filter(Boolean)) expect(messages[m!.id as string], `${step.id} ${m!.id}`).toBeTruthy();
      expect(TRY_CHAPTERS.some((c) => c.id === step.chapter), step.id).toBe(true);
      for (const ref of step.refs ?? []) expect(statSync(join(PUBLIC, ref.url)).size, ref.url).toBeGreaterThan(0);
      const art = step.art as Record<string, unknown>;
      const files = Object.values(art).flatMap((v) => (typeof v === "string" ? [v] : Array.isArray(v) ? v.map((item) => item.url) : [])).filter((v) => v.startsWith("/"));
      for (const file of files) {
        const real = "loop" in art && file === art.loop ? `${file}.mp4` : file;
        expect(statSync(join(PUBLIC, real)).size, `${step.id} ${real}`).toBeGreaterThan(0);
      }
    }
  });
});

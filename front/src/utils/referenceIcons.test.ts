/**
 * Icons for reference data that lives in the database (niches and AI models). The slugs come from the backend, so an unknown slug is a NORMAL event —
 * the backend can add a niche before the FE ships an icon for it — and every getter
 * must degrade to a placeholder rather than render `undefined` (a React crash).
 *
 * `getAiModelIcon` deliberately uses a DIFFERENT fallback from the niche icon:
 * GiBrain, the house AI glyph (Sparkles icons are banned in this codebase).
 */
import { describe, expect, test } from "vitest";
import {
  GiBrain,
  RiClaudeLine,
  RiGrokAiLine,
  RiOpenaiFill,
  SiGoogle,
} from "@/components/ui/reactIconsSubset";
import { Brain, HelpCircle } from "lucide-react";

import {
  aiModelIcons,
  fallbackIcon,
  getAiModelIcon,
  getNicheIcon,
  nicheIcons,
} from "./referenceIcons";

describe("reference icon getters", () => {
  // A known slug resolves to its mapped component.
  test("known slugs resolve to their mapped icon", () => {
    expect(getNicheIcon("ai")).toBe(Brain);
  });

  // An unknown slug must render the placeholder, not crash the list.
  test("getNicheIcon falls back to HelpCircle for an unknown slug", () => {
    expect(getNicheIcon("definitely-not-a-slug")).toBe(fallbackIcon);
    expect(fallbackIcon).toBe(HelpCircle);
  });

  // The AI getter has its own fallback, because an unknown MODEL is still an
  // AI model and a question mark would read as "broken".
  test("getAiModelIcon falls back to GiBrain, not HelpCircle", () => {
    expect(getAiModelIcon("opus")).toBe(RiClaudeLine);
    expect(getAiModelIcon("unknown")).toBe(GiBrain);
    expect(getAiModelIcon("unknown")).not.toBe(fallbackIcon);
  });

  // A model is a DB row: one can be added (or renamed) with no FE deploy, and
  // before the family fallback every such row rendered as the generic brain.
  test.each([
    ["gemini-flash-lite-9", SiGoogle],
    ["claude-haiku-5", RiClaudeLine],
    ["gpt-6-mini", RiOpenaiFill],
    ["grok-5", RiGrokAiLine],
  ])("getAiModelIcon infers the vendor for an unmapped %s", (slug, expected) => {
    expect(aiModelIcons[slug]).toBeUndefined();
    expect(getAiModelIcon(slug)).toBe(expected);
  });

  // A `null`/`undefined` slug reaches these getters from partially-loaded reference
  // rows; the `??` must catch it rather than index with "undefined".
  test("a nullish slug still returns a renderable icon", () => {
    expect(getNicheIcon(undefined as unknown as string)).toBe(fallbackIcon);
    expect(getAiModelIcon(null as unknown as string)).toBe(GiBrain);
  });

  test("every registry entry is a renderable component", () => {
    for (const registry of [nicheIcons, aiModelIcons]) {
      for (const [slug, Icon] of Object.entries(registry)) {
        expect(Icon, slug).toBeTruthy();
      }
    }
  });
});

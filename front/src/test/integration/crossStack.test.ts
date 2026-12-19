import { existsSync, readFileSync } from "node:fs";

import { dirname, resolve } from "node:path";

import { fileURLToPath } from "node:url";

import { createIntl } from "react-intl";

import { expect, it } from "vitest";

import en from "@/locales/en.json";

import {
  imageTypeError,
  mediaRulesError,
  type AttachmentKinds,
} from "@/components/post/postMediaCompatibility";

import {
  REPO_ROOT,
  describeCrossStack,
  pyLiteralUnion,
  readBackendSource,
  tsUnion,
} from "@/test/support/backend";

// The catalog-driven rules, read for X and Bluesky: each old case still holds.
const xMediaCompatibilityError = (intl: Parameters<typeof mediaRulesError>[0], shape: AttachmentKinds, part?: number) =>
  mediaRulesError(intl, "x", shape, part)
const blueskyMediaCompatibilityError = (intl: Parameters<typeof mediaRulesError>[0], shape: AttachmentKinds, part?: number) =>
  mediaRulesError(intl, "bluesky", shape, part)

const FRONT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");

const readFrontendSource = (relPath: string) => readFileSync(resolve(FRONT, relPath), "utf8");

function pythonMessages(src: string): Set<string> {
  const literals: { start: number; end: number; text: string }[] = [];
  for (const m of src.matchAll(/(?:\bf)?"((?:\\.|[^"\\])*)"/g)) {
    literals.push({ start: m.index!, end: m.index! + m[0].length, text: m[1] });
  }
  const joined = new Set<string>();
  for (let i = 0; i < literals.length; i++) {
    let text = literals[i].text;
    while (
      i + 1 < literals.length &&
      /^\s*$/.test(src.slice(literals[i].end, literals[i + 1].start))
    ) {
      i++;
      text += literals[i].text;
    }
    joined.add(text.replace(/\{suffix\}/g, ""));
  }
  return joined;
}

const enIntl = createIntl({ locale: "en", messages: en });

describeCrossStack("The publish preflight copy the composer previews", () => {
  // The preflight, and Bluesky's and LinkedIn's media rules split out of it.
  const PREFLIGHT = ["app/services/publish_media_preflight.py", "app/services/publish_media_networks.py"];
  // The collectors word their counts from each provider's MediaRules
  // (f"X supports at most {videos} video"), so fill those in from the provider file.
  const mediaRules = (network: "x" | "bluesky" | "linkedin") => {
    const src = readBackendSource(`app/services/networks/${network}.py`);
    const count = (field: string) => {
      const match = new RegExp(`\\b${field}=(\\d+)`).exec(src);
      if (!match) throw new Error(`networks/${network}.py: no ${field}= found`);
      return match[1];
    };
    return { images: count("max_images"), gifs: count("max_gifs"), videos: count("max_videos") };
  };
  const backendMessages = () => {
    const rules = { X: mediaRules("x"), Bluesky: mediaRules("bluesky"), LinkedIn: mediaRules("linkedin") };
    return new Set(
      PREFLIGHT.flatMap((path) => [...pythonMessages(readBackendSource(path))]).map((text) => {
        const network = /^(X|Bluesky|LinkedIn) /.exec(text)?.[1] as keyof typeof rules | undefined;
        if (!network) return text;
        // X and Bluesky word {images}; LinkedIn's collector reads {rules.max_images}.
        return text.replace(
          /\{(?:rules\.max_)?(images|gifs|videos)\}/g,
          (_m, name: "images" | "gifs" | "videos") => rules[network][name],
        );
      }),
    );
  };

  /**
   * The composer blocks the post BEFORE the request with its own copy; the
   * publish boundary blocks it after, with the backend's. If the two ever word
   * it differently the user is told two different things about one rule — and
   * the FE string is the one they see first, so it is the one that must match.
   */
  const CASES: [string, string | null][] = [
    ["at most 1 video", xMediaCompatibilityError(enIntl, { images: 0, videos: 2, gifs: 0 })],
    ["one GIF plus a still", xMediaCompatibilityError(enIntl, { images: 2, videos: 0, gifs: 1 })],
    ["GIF plus a video", xMediaCompatibilityError(enIntl, { images: 1, videos: 1, gifs: 1 })],
    ["still plus a video", xMediaCompatibilityError(enIntl, { images: 1, videos: 1, gifs: 0 })],
    ["one image past the cap", xMediaCompatibilityError(enIntl, { images: 21, videos: 0, gifs: 0 })],
    ["bluesky mixed media", blueskyMediaCompatibilityError(enIntl, { images: 1, videos: 1, gifs: 0 })],
    // LinkedIn's image types (JPEG, PNG and GIF only); its counts are the catalog's (mediaRulesError).
    ["linkedin image types", imageTypeError(enIntl, "linkedin", ["image/webp"])],
    ["linkedin mixed media", mediaRulesError(enIntl, "linkedin", { images: 1, videos: 1, gifs: 0 })],
  ];

  it.each(CASES)("words %s the same as the backend does", (_case, message) => {
    const backend = backendMessages();

    expect(message).not.toBeNull();
    expect(backend.has(message!)).toBe(true);
  });

  it("has a frontend equivalent for every X, Bluesky and LinkedIn refusal the backend can raise", () => {
    const backend = [...backendMessages()].filter((text) =>
      /^(X|Bluesky|LinkedIn) (supports|accepts) /.test(text),
    );
    const frontend = new Set(CASES.map(([, message]) => message));

    // Catches the other direction: a NEW backend rule the composer never learned,
    // which shows up as a 400 at publish time with no warning in the editor.
    expect(backend.filter((text) => !frontend.has(text))).toEqual([]);
    expect(backend.length).toBeGreaterThanOrEqual(7);
  });
});


describeCrossStack("The start page's attention vocabulary", () => {
  /**
   * WHY: `/api/home/attention` decides what "needs attention" means and ships the
   * result as a list of keys; the start page's strip is a lookup over that
   * list. A key added on one side only is silently inert — the
   * backend flags a problem nobody renders, or the frontend waits for a signal
   * that never arrives. Neither shows up as an error anywhere.
   */
  it("agrees with the backend on every attention key", () => {
    const backend = pyLiteralUnion(readBackendSource("app/schemas/home.py"), "AttentionKey");
    const frontend = tsUnion(readFrontendSource("types/home.ts"), "AttentionKey");

    expect(frontend).toEqual(backend);
  });

});

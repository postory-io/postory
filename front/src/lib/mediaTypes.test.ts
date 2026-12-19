/**
 * `lib/mediaTypes.ts` is a hand-copied mirror of three separate backend limits, and
 * every one of them fails LATE and expensively when it drifts:
 *
 *  - the allowlist mirrors `back/app/services/media_types.py` — a mismatch means the user
 *    picks a file, waits for the upload, and gets a 400 from the presign endpoint;
 *  - the video cap mirrors `back/app/plans.py` `max_video_bytes` per tier;
 *  - Bluesky's video cap is read from the network catalog (`blueskyVideoLimit`), a
 *    PUBLISH cap, not an upload cap — a user may upload 400 MB and only Bluesky
 *    rejects it.
 *
 * `resolveMediaFile` is the only non-trivial function: Safari reports `.mov` with an
 * empty `file.type`, so the MIME is guessed from the extension and the File is
 * RE-WRAPPED, because the presigned PUT `Content-Type` and the backend allowlist must
 * agree or the upload 403s at S3.
 */
import { describe, expect, test } from "vitest";

import { makeFile } from "@/test/fakes/files";
import { describeCrossStack, pyStringSet, readBackendSource, readContract } from "@/test/support/backend";
import type { NetworksCatalog } from "@/lib/networkLimits";

import {
  ALLOWED_AUDIO_TYPES,
  ALLOWED_IMAGE_TYPES,
  ALLOWED_VIDEO_TYPES,
  ALL_ALLOWED_TYPES,
  FREE_MAX_VIDEO_SIZE,
  MAX_AUDIO_SIZE,
  VISUAL_TYPES,
  audioFormatNames,
  mediaKindOf,
  PAID_MAX_VIDEO_SIZE,
  blueskyVideoLimit,
  oversizedVideo,
  isVideoType,
  resolveMediaFile,
  videoSizeLimit,
} from "./mediaTypes";

describe("videoSizeLimit", () => {
  // P0. ONE cap since the pay-as-you-go sunset: every slug — anonymous,
  // still-loading, free, or a legacy paid tier on a stale session — gets 4 GB.
  test.each([
    ["undefined", undefined],
    ["null", null],
    ["empty string", ""],
    ["free", "free"],
    ["creator", "creator"],
    ["pro", "pro"],
    ["max", "max"],
  ])("%s gets the single 4 GB cap", (_label, plan) => {
    expect(videoSizeLimit(plan as string | null | undefined)).toBe(4 * 1024 ** 3);
  });

  // The rule is "any non-free slug is paid", so a slug the FE has never seen
  // (a new tier, an admin grant) leans permissive rather than locking a payer out.
  test("an unknown non-free slug is treated as paid", () => {
    expect(videoSizeLimit("enterprise")).toBe(4 * 1024 ** 3);
  });
});

describe("oversizedVideo against Bluesky's catalog cap", () => {
  const cap = () => blueskyVideoLimit()!;

  test("the cap is the catalog's: the lexicon's 300,000,000 bytes", () => {
    expect(cap()).toBe(300_000_000);
  });

  test("no videos means nothing to block", () => {
    expect(oversizedVideo([], cap())).toBeNull();
  });

  // P0. The comparison is strictly `>`, matching the backend's
  // `PostMedia.file_size > MAX_VIDEO_BYTES`. An `>=` here would block a video the
  // backend happily publishes.
  test("exactly the cap is allowed", () => {
    expect(oversizedVideo([cap()], cap())).toBeNull();
  });

  test("one byte over the cap is reported", () => {
    expect(oversizedVideo([cap() + 1], cap())).toBe(cap() + 1);
  });

  // The largest offender is returned, so the warning quotes the worst file.
  test("reports the largest offender and ignores the ones that fit", () => {
    expect(oversizedVideo([400e6, 500e6, 50e6], cap())).toBe(500e6);
  });

  test("no cap known (catalog not loaded) blocks nothing", () => {
    expect(oversizedVideo([500e6], null)).toBeNull();
  });
});

describe("isVideoType", () => {
  // Drives the video/image branch in every upload hook; a GIF is an IMAGE
  // here, which is what X's "1 GIF or 1 video" rule depends on.
  test.each([
    ["video/mp4", true],
    ["video/quicktime", true],
    ["image/gif", false],
    ["video/webm", false],
    ["", false],
  ])("%s -> %s", (mime, expected) => {
    expect(isVideoType(mime)).toBe(expected);
  });
});

describe("resolveMediaFile", () => {
  // A correctly-typed File is passed through by REFERENCE. Re-wrapping it
  // would copy the bytes for nothing on every pick.
  test("a correctly typed image is returned unwrapped", () => {
    const input = makeFile("a.png", { type: "image/png" });
    const result = resolveMediaFile(input);
    expect(result).toEqual({ file: input, isVideo: false, isAudio: false, mime: "image/png" });
    expect(result?.file).toBe(input);
  });

  // P0. The Safari case. The File MUST be re-wrapped, otherwise the presigned
  // PUT is sent with an empty Content-Type and the object lands untyped.
  test("a .mov with no browser type is re-wrapped as video/quicktime", () => {
    const input = makeFile("clip.mov", { type: "" });
    const result = resolveMediaFile(input);
    expect(result?.mime).toBe("video/quicktime");
    expect(result?.isVideo).toBe(true);
    expect(result?.file).not.toBe(input);
    expect(result?.file.type).toBe("video/quicktime");
    expect(result?.file.name).toBe("clip.mov");
  });

  // Extensions arrive in every case from the OS file picker.
  test("the extension guess is case-insensitive", () => {
    const result = resolveMediaFile(makeFile("CLIP.MOV", { type: "" }));
    expect(result?.mime).toBe("video/quicktime");
    expect(result?.isVideo).toBe(true);
  });

  // An unsupported type is rejected here, before any network call.
  test("an unsupported type is rejected", () => {
    expect(resolveMediaFile(makeFile("a.pdf", { type: "application/pdf" }))).toBeNull();
  });

  // `"noextension".split(".").pop()` returns the whole name, which is not a
  // key in EXT_TO_MIME. Pinned so the guard is never "simplified" away.
  test("a file with no extension is rejected", () => {
    expect(resolveMediaFile(makeFile("noextension", { type: "" }))).toBeNull();
  });

  // A GIF is allowed and is NOT a video, which is what routes it into the
  // image branch of the X compatibility rules.
  test("a GIF is allowed and counted as an image", () => {
    const input = makeFile("a.gif", { type: "image/gif" });
    const result = resolveMediaFile(input);
    expect(result).toEqual({ file: input, isVideo: false, isAudio: false, mime: "image/gif" });
  });

  test("every allowed type resolves to itself", () => {
    for (const mime of ALL_ALLOWED_TYPES) {
      const result = resolveMediaFile(makeFile("f.bin", { type: mime }), { audio: true });
      expect(result?.mime, mime).toBe(mime);
    }
  });

  // A post's and the library's uploads take audio; the feedback form never does.
  test("audio resolves only where the caller takes it", () => {
    const mp3 = makeFile("song.mp3", { type: "audio/mpeg" });
    expect(resolveMediaFile(mp3)).toBeNull();
    expect(resolveMediaFile(mp3, { audio: true })).toEqual({ file: mp3, isVideo: false, isAudio: true, mime: "audio/mpeg" });
  });

  test("an audio file with no browser type is read from its extension", () => {
    for (const [name, mime] of [["a.m4a", "audio/mp4"], ["a.WAV", "audio/wav"], ["a.opus", "audio/opus"], ["a.ogg", "audio/ogg"], ["a.mp3", "audio/mpeg"]]) {
      const result = resolveMediaFile(makeFile(name, { type: "" }), { audio: true });
      expect(result?.mime, name).toBe(mime);
      expect(result?.isAudio, name).toBe(true);
      expect(result?.file.type, name).toBe(mime);
    }
    expect(resolveMediaFile(makeFile("a.m4a", { type: "" }))).toBeNull();
  });
});

describe("audio helpers", () => {
  test("mediaKindOf reads media_type first, then the MIME type", () => {
    expect(mediaKindOf("audio")).toBe("audio");
    expect(mediaKindOf("video")).toBe("video");
    expect(mediaKindOf(null, "audio/mpeg")).toBe("audio");
    expect(mediaKindOf(null, "video/mp4")).toBe("video");
    expect(mediaKindOf(undefined, "image/png")).toBe("image");
    expect(mediaKindOf("something", null)).toBe("image");
  });

  test("audioFormatNames names the formats people know, every one for null", () => {
    expect(audioFormatNames(["audio/mpeg", "audio/x-m4a"])).toEqual(["MP3", "M4A"]);
    expect(audioFormatNames(null)).toEqual(["MP3", "M4A", "WAV", "OGG", "Opus"]);
    expect(MAX_AUDIO_SIZE).toBe(50 * 1024 * 1024);
  });
});

describe("type constants", () => {
  // The composite list is what `<input accept>` and the guard both read; a
  // duplicate or a dropped entry silently narrows or widens what users can pick.
  test("ALL_ALLOWED_TYPES is exactly images, videos then audio, with no duplicates", () => {
    expect(VISUAL_TYPES).toEqual([...ALLOWED_IMAGE_TYPES, ...ALLOWED_VIDEO_TYPES]);
    expect(ALL_ALLOWED_TYPES).toEqual([...ALLOWED_IMAGE_TYPES, ...ALLOWED_VIDEO_TYPES, ...ALLOWED_AUDIO_TYPES]);
    expect(new Set(ALL_ALLOWED_TYPES).size).toBe(ALL_ALLOWED_TYPES.length);
  });
});

/**
 * Parity with the values these constants claim to mirror (read from `back/`).
 */
describeCrossStack("mirrors the backend limits", () => {
  /**
   * Every byte limit on the backend is written as a PRODUCT (`100 * 1024 * 1024`).
   * `pyIntConst` from the shared helpers stops at the first literal and would
   * silently compare against `100`, so these read the whole expression.
   */
  const product = (expression: string): number =>
    expression
      .split("*")
      .map((part) => (part.trim() === "_GB" ? 1024 ** 3 : Number(part.trim().replace(/_/g, ""))))
      .reduce((a, b) => a * b, 1);

  test("Bluesky's video cap equals the network registry's (back/contracts/networks.json)", () => {
    const { networks } = readContract<NetworksCatalog>("networks");
    expect(blueskyVideoLimit()).toBe(networks.find((n) => n.platform === "bluesky")?.media.max_video_bytes);
  });

  test("the single video cap equals plans.py max_video_bytes", () => {
    // One tier since the pay-as-you-go sunset — every catalog entry (and both
    // FE constants, kept as aliases) must carry the same cap.
    const src = readBackendSource("app/plans.py");
    const caps = [...src.matchAll(/max_video_bytes\s*=\s*((?:\d[\d_]*\s*\*\s*)*(?:\d[\d_]*|_GB))/gi)].map(
      (m) => product(m[1]),
    );
    expect(caps.length).toBeGreaterThanOrEqual(1);
    expect(Math.min(...caps)).toBe(FREE_MAX_VIDEO_SIZE);
    expect(Math.max(...caps)).toBe(PAID_MAX_VIDEO_SIZE);
  });

  test("the allowed MIME types equal the canonical backend allowlists", () => {
    const src = readBackendSource("app/services/media_types.py");
    const backendImages = pyStringSet(src, "ALLOWED_IMAGE_TYPES");
    const backendVideos = pyStringSet(src, "ALLOWED_VIDEO_TYPES");
    expect(new Set(ALLOWED_IMAGE_TYPES)).toEqual(backendImages);
    expect(new Set(ALLOWED_VIDEO_TYPES)).toEqual(backendVideos);
    expect(new Set(ALLOWED_AUDIO_TYPES)).toEqual(pyStringSet(src, "ALLOWED_AUDIO_TYPES"));
    expect(src).toContain(`MAX_AUDIO_SIZE = ${MAX_AUDIO_SIZE / 1024 / 1024} * 1024 * 1024`);
  });
});

/**
 * `processImage` downscales a picked image to 2160 px before upload. Its job is to
 * be INVISIBLE: it must return the original File whenever no resize is needed (so a
 * GIF keeps animating, a video is untouched, and a small photo is not re-encoded),
 * and it must close every ImageBitmap it opens — a leaked bitmap is real, unbounded
 * browser memory, not a test artefact.
 *
 * jsdom implements neither `createImageBitmap` nor `OffscreenCanvas`, so both are
 * installed from `@/test/fakes/canvas`, which also records the canvas dimensions the
 * resizer chose — the arithmetic is the part that silently distorts an image.
 */
import { afterEach, describe, expect, test } from "vitest";

import { installCanvasFakes, type CanvasFakes } from "@/test/fakes/canvas";
import { makeFile } from "@/test/fakes/files";

import { processImage } from "./imageProcessing";

let canvas: CanvasFakes;

afterEach(() => {
  canvas?.restore();
});

function install(width: number, height: number) {
  canvas = installCanvasFakes({ width, height });
  return canvas;
}

describe("processImage passes files through untouched", () => {
  // A video must never reach the image pipeline; decoding one would throw.
  test("a video is returned as-is and no bitmap is decoded", async () => {
    install(4000, 4000);
    const file = makeFile("clip.mp4", { type: "video/mp4" });

    expect(await processImage(file)).toBe(file);
    expect(canvas.bitmaps).toHaveLength(0);
    expect(canvas.canvasSizes).toHaveLength(0);
  });

  // A GIF drawn to a canvas loses its animation, so it is excluded before
  // any decode happens.
  test("a GIF is returned as-is and no bitmap is decoded", async () => {
    install(4000, 4000);
    const file = makeFile("loop.gif", { type: "image/gif" });

    expect(await processImage(file)).toBe(file);
    expect(canvas.bitmaps).toHaveLength(0);
  });

  // Under the limit: the original File, and the bitmap that was opened to
  // measure it is closed.
  test("an image under the limit is returned as-is and its bitmap is closed", async () => {
    install(1920, 1080);
    const file = makeFile("photo.png", { type: "image/png" });

    expect(await processImage(file)).toBe(file);
    expect(canvas.canvasSizes).toHaveLength(0);
    expect(canvas.bitmaps[0].close).toHaveBeenCalledTimes(1);
  });

  // P0. 2160 exactly is NOT over the limit (`<=`), so a photo already at the
  // ceiling is not needlessly re-encoded.
  test("exactly 2160x2160 is not resized", async () => {
    install(2160, 2160);
    const file = makeFile("photo.png", { type: "image/png" });

    expect(await processImage(file)).toBe(file);
    expect(canvas.canvasSizes).toHaveLength(0);
    expect(canvas.bitmaps[0].close).toHaveBeenCalledTimes(1);
  });
});

describe("processImage resize arithmetic", () => {
  // The aspect ratio must be preserved on every orientation. A
  // swapped branch stretches every portrait photo the user uploads.
  test.each([
    ["landscape", 4000, 2000, [2160, 1080]],
    ["portrait", 2000, 4000, [1080, 2160]],
    ["square", 3000, 3000, [2160, 2160]],
  ])("a %s image resizes to %i x %i -> %j", async (_label, width, height, expected) => {
    install(width, height);

    await processImage(makeFile("photo.png", { type: "image/png" }));

    expect(canvas.canvasSizes).toEqual([expected]);
  });

  // Rounding, not truncation: 1000/4001*2160 = 539.86.
  test("the scaled dimension is rounded", async () => {
    install(4001, 1000);

    await processImage(makeFile("photo.jpg", { type: "image/jpeg" }));

    expect(canvas.canvasSizes).toEqual([[2160, 540]]);
  });

  // The returned File keeps the caller's name and type, because the upload
  // hook derives the R2 key and the presigned Content-Type from them.
  test("the resized file keeps the original name and type", async () => {
    install(4000, 2000);
    const file = makeFile("holiday.jpg", { type: "image/jpeg" });

    const out = await processImage(file);

    expect(out).not.toBe(file);
    expect(out.name).toBe("holiday.jpg");
    expect(out.type).toBe("image/jpeg");
  });

  // The bitmap is released BEFORE the (potentially slow) encode starts, so
  // the decoded frame is not held alive for the duration of `convertToBlob`.
  test("the bitmap is closed before the blob encode starts", async () => {
    install(4000, 2000);
    let closedWhenEncodeStarted = false;
    canvas.convertToBlob.mockImplementationOnce(async () => {
      closedWhenEncodeStarted = canvas.bitmaps[0].close.mock.calls.length > 0;
      return new Blob(["x"], { type: "image/jpeg" });
    });

    await processImage(makeFile("holiday.jpg", { type: "image/jpeg" }));

    expect(closedWhenEncodeStarted).toBe(true);
    expect(canvas.bitmaps[0].close).toHaveBeenCalledTimes(1);
  });

  // A PNG stays a PNG — re-encoding it as JPEG would flatten its transparency.
  test("a PNG is encoded back as PNG", async () => {
    install(4000, 2000);

    await processImage(makeFile("logo.png", { type: "image/png" }));

    expect(canvas.convertToBlob).toHaveBeenCalledWith({ type: "image/png", quality: 1 });
  });
});

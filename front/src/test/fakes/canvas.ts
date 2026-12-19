/**
 * `createImageBitmap` + `OffscreenCanvas`.
 *
 * jsdom has neither, so `lib/imageProcessing.ts` throws on import-time use in
 * every test that touches the composer's image path. The handles are returned so
 * a test can assert on the canvas DIMENSIONS the resizer chose and on `close()`
 * being called (a leaked ImageBitmap is a real memory bug in the browser).
 */
import { vi, type Mock } from "vitest";

export interface FakeBitmap {
  width: number;
  height: number;
  close: Mock;
}

export interface CanvasFakes {
  /** Every ImageBitmap handed out, in creation order. */
  bitmaps: FakeBitmap[];
  /** `[width, height]` for every OffscreenCanvas constructed. */
  canvasSizes: [number, number][];
  drawImage: Mock;
  convertToBlob: Mock;
  /** Change what the next `createImageBitmap` reports. */
  setSourceSize: (width: number, height: number) => void;
  restore: () => void;
}

export function installCanvasFakes({
  width = 1600,
  height = 900,
  blobSize = 50_000,
  blobType = "image/webp",
}: { width?: number; height?: number; blobSize?: number; blobType?: string } = {}): CanvasFakes {
  const source = { width, height };
  const bitmaps: FakeBitmap[] = [];
  const canvasSizes: [number, number][] = [];

  const drawImage = vi.fn();
  const convertToBlob = vi.fn(async () => {
    const blob = new Blob(["x"], { type: blobType });
    Object.defineProperty(blob, "size", { value: blobSize, configurable: true });
    return blob;
  });

  const originalCreateImageBitmap = globalThis.createImageBitmap;
  const originalOffscreen = (globalThis as { OffscreenCanvas?: unknown }).OffscreenCanvas;

  globalThis.createImageBitmap = vi.fn(async () => {
    const bitmap: FakeBitmap = { width: source.width, height: source.height, close: vi.fn() };
    bitmaps.push(bitmap);
    return bitmap as unknown as ImageBitmap;
  }) as typeof createImageBitmap;

  class FakeOffscreenCanvas {
    constructor(
      public width: number,
      public height: number,
    ) {
      canvasSizes.push([width, height]);
    }
    getContext() {
      return { drawImage } as unknown as OffscreenCanvasRenderingContext2D;
    }
    convertToBlob(options?: { type?: string; quality?: number }) {
      return (convertToBlob as (o?: unknown) => Promise<Blob>)(options);
    }
  }
  (globalThis as { OffscreenCanvas?: unknown }).OffscreenCanvas = FakeOffscreenCanvas;

  const restore = () => {
    globalThis.createImageBitmap = originalCreateImageBitmap;
    (globalThis as { OffscreenCanvas?: unknown }).OffscreenCanvas = originalOffscreen;
  };

  return {
    bitmaps,
    canvasSizes,
    drawImage,
    convertToBlob,
    setSourceSize(w, h) {
      source.width = w;
      source.height = h;
    },
    restore,
  };
}

/**
 * `vi.mock("@/lib/imageProcessing")` factory. Use when a test wants the
 * composer's flow but not the resizer's arithmetic:
 *
 *   vi.mock("@/lib/imageProcessing", () => mockProcessImage());
 */
export function mockProcessImage(result?: { size?: number; type?: string; name?: string }) {
  const processImage = vi.fn(async (file: File) => {
    const out = new File(["x"], result?.name ?? file.name, { type: result?.type ?? file.type });
    Object.defineProperty(out, "size", { value: result?.size ?? file.size, configurable: true });
    return out;
  });
  return { processImage, default: processImage };
}

/**
 * Save frame: the still a chat video shows at the moment its player stands on.
 *
 * The browser takes it first — a hidden copy of the clip (`crossOrigin`, so the canvas may be read; storage answers
 * CORS for the app's origin), set to the same second, drawn on a canvas. The player itself is never touched, so a
 * refusal there cannot stop playback. Where the browser cannot (another origin, an old Safari, a timeout), the
 * server takes the same frame (`chatVideoFrame`; a Media library video's: `saveLibraryVideoFrame`, `libraryVideoFrameImage`). Each path ends in what the caller asked: a file to download, a
 * library file, or an unsent chat photo (the composer's tile).
 */
import {
  chatVideoFrame, confirmedToChatPhoto, deleteChatPhoto, saveChatPhotoToLibrary, uploadChatPhoto,
} from "@/services/chatAttachments";
import { libraryVideoFrameImage, saveLibraryVideoFrame, uploadLibraryFile } from "@/services/mediaLibrary";
import type { ChatPhoto } from "@/types/session";

/** A chat photo's cap: a bigger PNG goes as a JPEG. */
const MAX_PHOTO_BYTES = 8 * 1024 * 1024;
/** How long the browser gets before the server takes over. */
const BROWSER_TIMEOUT_MS = 10_000;

function waitFor(video: HTMLVideoElement, event: string, ms: number): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(() => { cleanup(); reject(new Error(`timeout ${event}`)); }, ms);
    const done = () => { cleanup(); resolve(); };
    const failed = () => { cleanup(); reject(new Error(`video error ${video.error?.code ?? ""}`)); };
    function cleanup() {
      window.clearTimeout(timer);
      video.removeEventListener(event, done);
      video.removeEventListener("error", failed);
    }
    video.addEventListener(event, done, { once: true });
    video.addEventListener("error", failed, { once: true });
  });
}

/** One painted frame after a seek: Safari may draw the old one (or black) until the new frame is composited. */
function painted(video: HTMLVideoElement): Promise<void> {
  const withCallback = video as HTMLVideoElement & { requestVideoFrameCallback?: (cb: () => void) => number };
  return new Promise((resolve) => {
    const timer = window.setTimeout(resolve, 300);
    const done = () => { window.clearTimeout(timer); resolve(); };
    if (withCallback.requestVideoFrameCallback) withCallback.requestVideoFrameCallback(done);
    else requestAnimationFrame(() => requestAnimationFrame(done));
  });
}

function toBlob(canvas: HTMLCanvasElement, type: string, quality?: number): Promise<Blob> {
  return new Promise((resolve, reject) => {
    // A tainted canvas throws here (SecurityError): the server path takes over.
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("empty frame"))), type, quality);
  });
}

/** The frame at `atSeconds` of the clip at `url`, taken in this browser; throws when it cannot. */
export async function frameInBrowser(url: string, atSeconds: number): Promise<Blob> {
  const video = document.createElement("video");
  video.crossOrigin = "anonymous";
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  // In the page (iOS loads nothing for a detached element), out of sight.
  video.setAttribute("aria-hidden", "true");
  video.style.cssText = "position:fixed;left:-9999px;top:0;width:2px;height:2px;opacity:0;pointer-events:none";
  document.body.appendChild(video);
  const deadline = new Promise<never>((_, reject) => window.setTimeout(() => reject(new Error("frame timeout")), BROWSER_TIMEOUT_MS));
  try {
    const work = (async () => {
      const loaded = waitFor(video, "loadeddata", BROWSER_TIMEOUT_MS);
      video.src = url;
      video.load();
      await loaded;
      const target = Math.min(Math.max(0, atSeconds), Number.isFinite(video.duration) ? video.duration : atSeconds);
      if (Math.abs(video.currentTime - target) > 0.001) {
        const sought = waitFor(video, "seeked", BROWSER_TIMEOUT_MS);
        video.currentTime = target;
        await sought;
      }
      await painted(video);
      const width = video.videoWidth;
      const height = video.videoHeight;
      if (!width || !height) throw new Error("no picture");
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const context = canvas.getContext("2d");
      if (!context) throw new Error("no canvas");
      context.drawImage(video, 0, 0, width, height);
      const png = await toBlob(canvas, "image/png");
      return png.size <= MAX_PHOTO_BYTES ? png : await toBlob(canvas, "image/jpeg", 0.92);
    })();
    return await Promise.race([work, deadline]);
  } finally {
    video.removeAttribute("src");
    video.load();
    video.remove();
  }
}

/** "Video 3 frame 0-04.5": a file name that sorts by moment and holds no `:` (Windows refuses it). */
export function frameFileName(videoName: string, atSeconds: number): string {
  const whole = Math.floor(atSeconds);
  const minutes = Math.floor(whole / 60);
  const seconds = (atSeconds - minutes * 60).toFixed(1).padStart(4, "0");
  return `${videoName} frame ${minutes}-${seconds}`;
}

function extension(type: string): string {
  return type === "image/jpeg" ? "jpg" : "png";
}

export interface FrameSource {
  /** The chat video's own file (`chatAttachmentId`), or with `library` the library file's id: the server's fallback reads it. */
  id: string;
  url: string;
  name: string;
  /** A Media library video (its folder: where the frame lands); none: a chat video. */
  library?: { folderId: string | null };
}

/** The frame as an unsent chat photo: uploaded from the browser, else made by the server. */
export async function frameAsChatPhoto(source: FrameSource, atSeconds: number): Promise<ChatPhoto> {
  let blob: Blob | null = null;
  try {
    blob = await frameInBrowser(source.url, atSeconds);
  } catch {
    blob = null;
  }
  if (blob) {
    const file = new File([blob], `${frameFileName(source.name, atSeconds)}.${extension(blob.type)}`, { type: blob.type });
    return confirmedToChatPhoto(await uploadChatPhoto(file));
  }
  if (source.library) throw new Error("a library video's frame has no server chat photo");
  return confirmedToChatPhoto(await chatVideoFrame(source.id, atSeconds));
}

/**
 * The frame as a library file named by its video and moment, and whether those bytes were there already. The
 * browser's frame goes up as a library upload; the server's is a chat photo saved to the library (a confirmed chat
 * photo always has its library twin, so its `duplicate` says nothing about this save: it is a new one).
 */
export async function frameToLibrary(source: FrameSource, atSeconds: number): Promise<{ duplicate: boolean }> {
  let blob: Blob | null = null;
  try {
    blob = await frameInBrowser(source.url, atSeconds);
  } catch {
    blob = null;
  }
  if (blob) {
    const file = new File([blob], `${frameFileName(source.name, atSeconds)}.${extension(blob.type)}`, { type: blob.type });
    return { duplicate: !!(await uploadLibraryFile(file, undefined, source.library?.folderId)).duplicate };
  }
  if (source.library) return { duplicate: !!(await saveLibraryVideoFrame(source.id, atSeconds)).duplicate };
  await saveChatPhotoToLibrary((await chatVideoFrame(source.id, atSeconds)).id);
  return { duplicate: false };
}

function saveBlob(blob: Blob, fileName: string): void {
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = fileName;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(href), 1000);
}

/** The frame saved as a file: straight from the browser, else the server's photo fetched and saved. */
export async function downloadFrame(source: FrameSource, atSeconds: number): Promise<void> {
  const name = frameFileName(source.name, atSeconds);
  try {
    const blob = await frameInBrowser(source.url, atSeconds);
    saveBlob(blob, `${name}.${extension(blob.type)}`);
    return;
  } catch {
    // the server takes it
  }
  if (source.library) {
    const blob = await libraryVideoFrameImage(source.id, atSeconds);
    saveBlob(blob, `${name}.${extension(blob.type)}`);
    return;
  }
  const photo = await chatVideoFrame(source.id, atSeconds);
  try {
    const response = await fetch(photo.url);
    if (!response.ok) throw new Error(`status ${response.status}`);
    const blob = await response.blob();
    saveBlob(blob, `${name}.${extension(blob.type)}`);
    // Only a file to save: the unsent photo it was goes (the sweep would take it later).
    deleteChatPhoto(photo.id).catch(() => {});
  } catch {
    // Storage would not hand the bytes to the page: open it to save from there (downloadPhoto's way).
    window.open(photo.url, "_blank", "noopener");
  }
}

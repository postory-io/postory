"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useIntl, type IntlShape } from "react-intl";

import type { ChatVideoGeneration } from "@/types/session";

import { PendingGradient } from "./PendingGradient";
import "./videoMaking.css";

/**
 * The making frame's shape: one wide, low rectangle whatever the clip's own ("…").
 */
const MAKING_RATIO = 2.2;

/**
 * A video being made, the full width of its column in one low wide rectangle: a flowing gradient
 * (PendingGradient, in the site's teal and lime) with, bottom left, what is happening now
 * (`children`) — the start photo, when there is one, faint behind it. Progress sits below the frame. CSS
 * transforms only (pendingGradient.css): still under prefers-reduced-motion, paused off screen.
 */
export function VideoMakingFrame({ photoUrl, videoUrl, fill = false, children }: {
  photoUrl?: string | null;
  /** A clip to show faint behind the gradient instead of a photo (Media's Recreate in 1080p: the clip it recreates). */
  videoUrl?: string | null;
  /** Fill the parent (a Media tile) instead of the chat's stage. */
  fill?: boolean;
  /** The status line, laid over the frame's bottom left. */
  children?: ReactNode;
}) {
  return (
    <PendingGradient
      testId="video-making-frame"
      className={fill ? "absolute inset-0" : "w-full rounded-2xl ring-1 ring-inset ring-white/10"}
      style={fill ? undefined : { aspectRatio: String(MAKING_RATIO) }}
    >
      {photoUrl ? (
        // eslint-disable-next-line @next/next/no-img-element -- the user's own start photo, faint behind the gradient
        <img src={photoUrl} alt="" className="absolute inset-0 size-full scale-110 object-cover opacity-25 blur-[6px] grayscale-[40%]" />
      ) : videoUrl ? (
        <video src={`${videoUrl}#t=0.1`} muted playsInline preload="metadata" aria-hidden
          className="absolute inset-0 size-full scale-110 object-cover opacity-30 blur-[4px] grayscale-[30%]" />
      ) : null}
      {children ? <span className="absolute inset-x-0 bottom-0 z-10 flex p-4 sm:p-5">{children}</span> : null}
    </PendingGradient>
  );
}

/** A clip's usual making time when the generation does not say (seconds). */
export const DEFAULT_EXPECTED_SECONDS = 60;

/** "0:33" from milliseconds. */
export function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/**
 * How full the bar is (0..1) `seconds` into a make expected to take `expected`: eased to 92 % at
 * the expected time (slowing as it nears it), then crawling toward 99 % — never full until done.
 */
export function videoMakingShare(seconds: number, expected: number): number {
  const t = Math.max(0, seconds) / Math.max(1, expected);
  if (t <= 1) return 0.92 * (1 - (1 - t) ** 2);
  return 0.92 + 0.07 * (1 - Math.exp(-(t - 1) * 1.5));
}

/** The expected seconds a generation or card carries (`expectedSeconds` / `expected_seconds`), if any. */
export function expectedSecondsOf(source: object | null | undefined): number | null {
  const record = (source ?? {}) as { expectedSeconds?: unknown; expected_seconds?: unknown };
  const value = record.expectedSeconds ?? record.expected_seconds;
  return typeof value === "number" && value > 0 ? value : null;
}

/** A usual making time in words ("40 s", "4 min"). */
export const usualTime = (seconds: number, { formatMessage }: Pick<IntlShape, "formatMessage">): string =>
  seconds < 90
    ? formatMessage({ id: "ai_video.making.usual_seconds", defaultMessage: "{n} s" }, { n: Math.round(seconds) })
    : formatMessage({ id: "ai_video.making.usual_minutes", defaultMessage: "{n} min" }, { n: Math.round(seconds / 60) });

/** Where a made video lands: the chat, the library or a post. */
export type VideoMakingDestination = "chat" | "library" | "post";

/**
 * A video being made: one line with its usual time, then the clip's own frame coming to life
 * (VideoMakingFrame, full width) with, over its bottom left, what is happening now in plain words (sending to the
 * model, the model making it, saving it where it goes) and, below it, the time so far against the usual time
 * and one bar filling over that time — slowing near its end, never full until the video is.
 */
export function VideoProgress({ status, startedAt, testId, photoUrl, heading = true, model, destination, expectedSeconds, edit = false }: {
  status: ChatVideoGeneration["status"];
  startedAt: number | null;
  testId: string;
  /** The start photo, faint behind the frame's dots. */
  photoUrl?: string | null;
  /** The line above the frame (the Generate video window says it in its own footer). */
  heading?: boolean;
  /** The model's name ("Grok Imagine Lite"); none: "the model". */
  model?: string | null;
  destination: VideoMakingDestination;
  /** How long this clip usually takes (the generation's `expectedSeconds`); none: a minute. */
  expectedSeconds?: number | null;
  /** An edit of the user's own clips (`videos.edit`): copied, no model is sent anything. */
  edit?: boolean;
}) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const known = typeof expectedSeconds === "number" && expectedSeconds > 0;
  const expected = known ? expectedSeconds : DEFAULT_EXPECTED_SECONDS;
  const seconds = startedAt ? Math.max(0, (now - startedAt) / 1000) : 0;
  const done = status === "succeeded";
  const share = done ? 1 : videoMakingShare(seconds, expected);
  const slow = !done && seconds > expected * 1.2;
  const where = destination === "post"
    ? formatMessage({ id: "ai_video.making.to_post", defaultMessage: "the post" })
    : destination === "library"
      ? formatMessage({ id: "ai_video.making.to_library", defaultMessage: "your library" })
      : formatMessage({ id: "ai_video.making.to_chat", defaultMessage: "the chat" });
  const saving = status === "finalizing" || done;
  const line = saving
    ? formatMessage({ id: "ai_video.making.saving", defaultMessage: "Saving to {destination}…" }, { destination: where })
    : slow
      ? formatMessage({ id: "ai_video.making.slow", defaultMessage: "Taking longer than usual — still working" })
      : edit
        ? formatMessage({ id: "ai_video.making.editing", defaultMessage: "Cutting and joining your clips" })
        : status === "queued"
        ? model
          ? formatMessage({ id: "ai_video.making.queued", defaultMessage: "Sending to {model}…" }, { model })
          : formatMessage({ id: "ai_video.making.queued_any", defaultMessage: "Sending to the model…" })
        : model
          ? formatMessage({ id: "ai_video.making.running", defaultMessage: "{model} is making your clip" }, { model })
          : formatMessage({ id: "ai_video.making.running_any", defaultMessage: "Making your clip" });
  return (
    <div className="flex w-full max-w-full flex-col gap-3" data-testid={testId}>
      {heading ? (
        <p className="text-sm text-dim" data-testid={`${testId}-heading`}>
          {known
            ? formatMessage({ id: "ai_video.making.usually", defaultMessage: "Making your video · usually about {time}" }, { time: usualTime(expected, intl) })
            : formatMessage({ id: "ai_video.making.any", defaultMessage: "Making your video…" })}
        </p>
      ) : null}
      <VideoMakingFrame photoUrl={photoUrl}>
        <span className="text-sm font-medium leading-5 text-white drop-shadow-[0_1px_2px_rgb(0_0_0/0.5)]" role="status" data-testid={`${testId}-step`}>{line}</span>
      </VideoMakingFrame>
      <span className="flex flex-col gap-2" data-step={status}>
        <span className="relative h-1 overflow-hidden rounded-full bg-line2" aria-hidden>
          <span
            className="absolute inset-0 origin-left rounded-full bg-spot transition-transform duration-1000 ease-linear motion-reduce:transition-none"
            style={{ transform: `scaleX(${share})` }}
            data-testid={`${testId}-bar`}
            data-share={share.toFixed(3)}
          />
          <span className="vmf-shine" />
        </span>
        {/* Under the bar, as a player's: where it will appear once it is slow, and the time against the usual one. */}
        {(startedAt || (!done && seconds > 180)) ? (
          <span className="flex items-baseline justify-between gap-3 text-xs leading-4 text-dim">
            <span className="min-w-0" data-testid={`${testId}-leave`}>
              {!done && seconds > 180
                ? formatMessage({ id: "ai_video.making.leave", defaultMessage: "You can leave; it'll appear in {destination}" }, { destination: where })
                : null}
            </span>
            {startedAt ? (
              <span aria-hidden className="ml-auto shrink-0 font-mono tabular-nums" data-testid={`${testId}-elapsed`}>
                {clock(seconds * 1000)}{!slow && seconds < expected ? ` / ~${clock(expected * 1000)}` : ""}
              </span>
            ) : null}
          </span>
        ) : null}
      </span>
    </div>
  );
}

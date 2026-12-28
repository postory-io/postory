"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { AI_VIDEO_START_REFUSALS } from "@/components/media/aiVideoText";
import { videoStartLimits, type VideoStartLimits } from "@/components/media/useAiVideoGeneration";
import { reportClientError } from "@/lib/reportClientError";
import { ApiError, apiRequest, isLimitError } from "@/services/api";
import { getAiVideoGeneration, startUpscale, type AiVideoGeneration, type AiVideoReferenceRef } from "@/services/aiVideos";
import { createSessionShadow } from "@/services/posts";
import { notifyCreditsSpent } from "@/services/usage";
import type { ChatVideoCard, ChatVideoGeneration } from "@/types/session";

/**
 * A chat video card's one click: `POST /api/videos/generate` with the
 * card's inputs — on the chat, or on its post (made a draft first when the board card has
 * none) — the offer it spends, a new idempotency key per press; then its progress, polled
 * every 3 s until it is made or failed.
 */

export const VIDEO_CARD_POLL_MS = 3000;

/**
 * What one click changes from the card's inputs: the people model's offer after a real-person refusal, or a checked offer's
 * Generate with its edited prompt and settings. An unset field keeps the card's.
 */
export interface VideoCardOverride {
  model?: string;
  aspect?: string;
  durationS?: number;
  resolution?: string;
  sound?: boolean;
  /** A start photo the card did not have: an element's character photo after a real-person refusal. */
  startFrame?: ChatVideoCard["startFrame"];
  /** A model that takes no end photo gets none (`null`). */
  endFrame?: ChatVideoCard["endFrame"];
  /** A model that can't put a photo into the clip takes none (`[]`). */
  referencePhotos?: ChatVideoCard["referencePhotos"];
  /** A model that follows no audio takes none (`[]`). */
  referenceAudios?: ChatVideoCard["referenceAudios"];
  /** A model that follows no reference clip takes none (`[]`): the people model after a real-person refusal. */
  referenceVideos?: ChatVideoCard["referenceVideos"];
  /** The prompt sent; with `promptAsIs` it goes to the model verbatim (no writer, no skills applied). */
  prompt?: string;
  promptAsIs?: boolean;
}

export interface StartVideoInput {
  video: ChatVideoCard;
  sessionId: string;
  /** The offer the click spends; none: a Regenerate of a made video (its own message). */
  offerId?: string | null;
  override?: VideoCardOverride | null;
  /** A post's video the new one takes the place of; absent, the card's own (a post video's Edit). */
  replaceMediaId?: string | null;
  /** A made video's Edit: the new clip gets a card of its own at the chat's end at once, whatever it is made for. */
  newCard?: boolean;
  /** A clip recreated in 1080p (an offer of a long one): this upscaler's key; its clip is the card's video. */
  upscaler?: string | null;
}

const frame = (ref: ChatVideoCard["startFrame"]) => (ref ? { kind: ref.kind, id: ref.id } : null);

/** The draft a post-target card's video lands on: its own, else its board card's (made now). */
export async function videoPostId(video: ChatVideoCard, sessionId: string): Promise<string | null> {
  if (video.postId) return video.postId;
  if (!video.sessionPostId) return null;
  return (await createSessionShadow(sessionId, video.sessionPostId)).db_post_id;
}

export async function startCardVideo({ video, sessionId, offerId, override, newCard, replaceMediaId = video.replaceMediaId }: StartVideoInput): Promise<AiVideoGeneration> {
  const use = {
    model: override?.model ?? video.model,
    aspect: override?.aspect ?? video.aspect,
    durationS: override?.durationS ?? video.durationS,
    resolution: override?.resolution ?? video.resolution,
    sound: override?.sound ?? video.sound,
  };
  const startFrame = override && "startFrame" in override ? override.startFrame ?? null : video.startFrame;
  const endFrame = override && "endFrame" in override ? override.endFrame ?? null : video.endFrame;
  const referencePhotos = override?.referencePhotos ?? video.referencePhotos ?? [];
  const referenceAudios = override?.referenceAudios ?? video.referenceAudios ?? [];
  const referenceVideos = override?.referenceVideos ?? video.referenceVideos ?? [];
  // The clip it continues: the server puts it first among the references, or takes its last frame.
  const continueVideo = video.continueVideo ?? null;
  // A checked offer sends its prompt as it is: the one it showed, or the user's edit.
  const asIs = override?.promptAsIs ?? !!video.confirm;
  const prompt = override?.prompt ?? (asIs && video.sentPrompt ? video.sentPrompt : video.prompt);
  const postId = video.target === "post" ? await videoPostId(video, sessionId) : null;
  const target = video.target === "post" && postId ? "post" : "chat";
  return apiRequest<AiVideoGeneration>("/api/videos/generate", {
    method: "POST",
    // A paid call: the key makes a network replay safe, never a 5xx replay.
    retryOnNetworkError: true,
    retryTransientStatus: false,
    body: {
      source: offerId ? "chat_offer" : "chat_card",
      model: use.model,
      prompt,
      ...(asIs ? { prompt_as_is: true } : {}),
      ...(video.skillIds?.length ? { skill_ids: video.skillIds } : {}),
      aspect: use.aspect,
      duration_s: use.durationS,
      resolution: use.resolution,
      sound: use.sound,
      ...(startFrame ? { start_frame: frame(startFrame) } : {}),
      ...(endFrame ? { end_frame: frame(endFrame) } : {}),
      ...(referenceVideos.length ? { reference_videos: referenceVideos.map((r) => ({ kind: r.kind, id: r.id })) } : {}),
      ...(referencePhotos.length ? { reference_photos: referencePhotos.map(frame) } : {}),
      ...(referenceAudios.length ? { reference_audios: referenceAudios.map((r) => ({ kind: r.kind, id: r.id })) } : {}),
      ...(continueVideo ? { continue_video: { kind: continueVideo.kind, id: continueVideo.id } } : {}),
      target,
      ...(target === "post" ? { post_id: postId } : { session_id: sessionId }),
      ...(offerId ? { offer_id: offerId } : newCard ? { card_session_id: sessionId } : {}),
      ...(target === "post" && replaceMediaId ? { replace_media_id: replaceMediaId } : {}),
      idempotency_key: crypto.randomUUID(),
    },
  });
}

/** A start refused before anything was paid: its code, for the card's words. */
export function startRefusalCode(err: unknown): string {
  if (err instanceof ApiError && err.code && AI_VIDEO_START_REFUSALS.has(err.code)) return err.code;
  return "start_failed";
}

/** The card's view of a generation, from the poll's answer. */
export function fromPoll(generation: AiVideoGeneration): ChatVideoGeneration {
  const status = (["queued", "running", "finalizing", "succeeded", "failed"] as const).find((s) => s === generation.status) ?? "running";
  return {
    id: generation.id,
    status,
    errorCode: generation.error_code ?? null,
    priceCredits: generation.price_credits,
    creditsCharged: generation.credits_charged,
    createdAt: generation.created_at ?? null,
    expectedSeconds: generation.expected_seconds ?? null,
    model: generation.model ?? null,
  };
}

export const videoRunning = (g: ChatVideoGeneration | null | undefined) =>
  !!g && (g.status === "queued" || g.status === "running" || g.status === "finalizing");

export type VideoCardRun =
  | { kind: "idle" }
  | { kind: "starting" }
  | ({ kind: "refused"; code: string } & VideoStartLimits);

/** The limits a failed or refused card's words name (`aiVideoFailureText`): this press's, else the card's own. */
export function cardLimits(run: VideoCardRun, generation: ChatVideoGeneration | null | undefined): VideoStartLimits {
  if (run.kind === "refused") return { retryAt: run.retryAt, limit: run.limit };
  return { retryAt: generation?.retryAt ? Date.parse(generation.retryAt) : null, limit: null };
}

/**
 * A card's click and its progress. `generation` is the newest one: the card's (read on
 * the session's GET) until this card starts or polls its own. A running one is polled
 * (also after a reload); when it settles, `onSettled` re-reads the session, which brings
 * the made video's own message.
 */
export function useVideoCardRun(cardGeneration: ChatVideoGeneration | null, onSettled?: () => void) {
  const [own, setOwn] = useState<ChatVideoGeneration | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [run, setRun] = useState<VideoCardRun>({ kind: "idle" });
  const alive = useRef(true);
  const following = useRef<string | null>(null);
  const settledRef = useRef(onSettled);
  useEffect(() => { settledRef.current = onSettled; }, [onSettled]);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; following.current = null; };
  }, []);

  // A newer click the card reads on a reload (made in the dialog) replaces this card's own.
  const cardId = cardGeneration?.id ?? null;
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the session's newer read takes over
    setOwn((prev) => (prev && cardId && prev.id !== cardId ? null : prev));
  }, [cardId]);
  // The same generation: whichever has settled is the news.
  const generation = !own ? cardGeneration
    : !cardGeneration || cardGeneration.id !== own.id ? own
      : videoRunning(cardGeneration) ? own : cardGeneration;
  // The timer counts from when the shown generation was asked for — the session's read too, so a reload
  // mid-make shows the true time at once, not from its first poll; else this card's own start.
  const createdAt = generation?.createdAt ? Date.parse(generation.createdAt) : NaN;
  const shownStartedAt = Number.isFinite(createdAt) ? createdAt : startedAt;

  const follow = useCallback(async (id: string) => {
    if (following.current === id) return;
    following.current = id;
    while (alive.current && following.current === id) {
      await new Promise((resolve) => setTimeout(resolve, VIDEO_CARD_POLL_MS));
      if (!alive.current || following.current !== id) return;
      try {
        const polled = await getAiVideoGeneration(id);
        if (!alive.current || following.current !== id) return;
        setOwn(fromPoll(polled));
        if (polled.created_at) setStartedAt(Date.parse(polled.created_at));
        if (polled.status === "succeeded" || polled.status === "failed") {
          following.current = null;
          if (polled.status === "succeeded") notifyCreditsSpent();
          settledRef.current?.();
          return;
        }
      } catch (err) {
        // Retry a missed read until the server's bounded lifecycle settles it.
        reportClientError("poll chat video generation", err);
      }
    }
  }, []);

  // A running one read on load (a reload mid-make, a click in the dialog) is followed too.
  const runningId = videoRunning(generation) ? generation?.id ?? null : null;
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a poll of the server: its state lands after each await
    if (runningId) void follow(runningId);
  }, [runningId, follow]);

  const start = useCallback(async (input: StartVideoInput) => {
    setRun({ kind: "starting" });
    try {
      const clip = input.video.referenceVideos?.[0];
      const made = input.upscaler && clip
        ? await startUpscale({ video: { kind: clip.kind as AiVideoReferenceRef["kind"], id: clip.id }, upscaler: input.upscaler, sessionId: input.sessionId, offerId: input.offerId })
        : await startCardVideo(input);
      if (!alive.current) return;
      setOwn(fromPoll(made));
      setStartedAt(made.created_at ? Date.parse(made.created_at) : Date.now());
      setRun({ kind: "idle" });
      if (made.status === "succeeded" || made.status === "failed") settledRef.current?.();
    } catch (err) {
      if (!alive.current) return;
      // Short of credits: the shared Buy credits dialog (apiRequest raised it); the card stays as it was.
      if (isLimitError(err)) return setRun({ kind: "idle" });
      const code = startRefusalCode(err);
      if (code === "start_failed") reportClientError("start chat video generation", err);
      setRun({ kind: "refused", code, ...videoStartLimits(err) });
    }
  }, []);

  /** A generation started elsewhere (Recreate in 1080p's window) that this card follows. */
  const adopt = useCallback((made: AiVideoGeneration) => {
    setOwn(fromPoll(made));
    setStartedAt(made.created_at ? Date.parse(made.created_at) : Date.now());
    if (made.status === "succeeded" || made.status === "failed") settledRef.current?.();
  }, []);

  return { generation, startedAt: shownStartedAt, run, start, adopt };
}

/** What marks an upscale's card in the chat (its "Video N in 1080p" line). */
export const UPSCALE_LINE = '[data-testid="video-offer-upscale-source"]';

/**
 * Scrolls to the newest element `selector` finds once one more than now is on the page (a card a reload brings
 * to the chat's end); gives up after a few seconds.
 */
export function showNewest(selector: string, waitMs = 5000): void {
  const before = document.querySelectorAll(selector).length;
  const until = Date.now() + waitMs;
  const look = () => {
    const found = document.querySelectorAll(selector);
    if (found.length > before) {
      found[found.length - 1].scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    if (Date.now() < until) window.setTimeout(look, 200);
  };
  window.setTimeout(look, 200);
}

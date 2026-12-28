"use client";

import { useState } from "react";
import { useIntl, type IntlShape } from "react-intl";

import { AiVideoDialog, type AiVideoDialogTarget } from "@/components/media/AiVideoDialog";
import { aiVideoAspectLabel, isVideoEdit, videoEditLabel, videoModelLabel } from "@/components/media/aiVideoText";
import type { AiVideoPrefill, AiVideoReference, AiVideoReferenceAudio, AiVideoSource } from "@/components/media/useAiVideoForm";
import { Hint } from "@/components/ui/tooltip";

import { expectedSecondsOf } from "./VideoMakingFrame";
import { videoPostId } from "./videoCardRun";
import type { AiVideoModels, AiVideoReferenceRef } from "@/services/aiVideos";
import type { ComposerFill } from "@/components/chat/imageMode/useComposerImageSettings";
import type { ActionCard, ChatPhoto, ChatVideoCard, ChatVideoFrame } from "@/types/session";

import type { ChatDeleteOptions } from "./DeleteEverywhereDialog";

/** The making frame lives beside its look (VideoMakingFrame), free of the dialog import here. */
export { VideoProgress } from "./VideoMakingFrame";

/** What a chat card's making frame says: the model by name, where the clip lands, its usual time. */
export function videoMakingProps(video: ChatVideoCard, generation: object | null, catalogue: AiVideoModels | null) {
  // The model the video is made with: a press with other settings (a checked offer's Edit, "Make it with …") is
  // not the card's first choice.
  const running = (generation as { model?: unknown } | null)?.model;
  const model = typeof running === "string" && running ? running : video.model;
  return {
    model: videoModelLabel(model, catalogue),
    destination: video.target === "post" ? "post" as const : "chat" as const,
    expectedSeconds: expectedSecondsOf(generation) ?? expectedSecondsOf(video),
    edit: isVideoEdit(video.model),
  };
}

/** What a chat video card can do (none: a read-only view). */
export interface VideoCardActions {
  sessionId: string;
  /** The session re-read: a made video's own message, where an offer's click stands. */
  reload: () => void;
  /** A made video's Delete, as a chat photo's; `everywhere`: from Media too. */
  deleteVideo?: (photo: ChatPhoto, options?: ChatDeleteOptions) => Promise<void>;
  /** A made video's Edit: a card under it with everything it was made from, to change and make again. */
  edit?: (video: ChatVideoCard) => void;
  /** The made video whose Edit is open (its chat file), one at a time; `closeEdit` closes it. */
  editing?: string | null;
  closeEdit?: () => void;
  /** Words and files put in the composer to send (a card's Write a post, a refused card's two ways): never sent. */
  compose?: (fill: ComposerFill) => void;
}

/** A stand-in clip for a card that carries none (the card then renders nothing). */
export const EMPTY_VIDEO: ChatVideoCard = {
  prompt: "", model: "", aspect: "", durationS: 0, resolution: "", sound: false, startFrame: null, endFrame: null,
  referenceVideos: [], referencePhotos: [], target: "chat", postId: null, sessionPostId: null, priceCredits: 0, generation: null, chatAttachmentId: null, videoN: null,
  url: null, posterUrl: null, durationSeconds: null, width: null, height: null, placed: null, placeReason: null, placedOn: [],
};

/**
 * The video offers that can still be started after later messages: the newest checked one — a question about it ("why
 * HappyWan?") or a talk on something else leaves it and the user's changes on it; a newer one takes its place — and the
 * newest of each part of a video in parts (its parts are offered together, pressed one by one).
 */
export function newestVideoOffers(messages: readonly { cards?: readonly ActionCard[] | null }[]): Set<string> {
  const parts = new Map<string, string>();
  let checked: string[] = [];
  for (const message of messages) {
    const own: string[] = [];
    for (const card of message.cards ?? []) {
      if (card.kind !== "video_offer" || !card.offerId) continue;
      const series = card.video?.series;
      if (series) parts.set(`${series.title.toLowerCase()}|${series.part}`, card.offerId);
      else if (card.video?.confirm) own.push(card.offerId);
    }
    if (own.length) checked = own;
  }
  return new Set([...parts.values(), ...checked]);
}

/** The chat file a made video is ("Video N"), for Add to post and Download. */
export function videoPhoto(video: ChatVideoCard): ChatPhoto | null {
  if (!video.chatAttachmentId) return null;
  return {
    id: video.chatAttachmentId, video: true, url: video.url,
    ...(video.videoN ? { n: video.videoN } : {}), width: video.width, height: video.height, expired: !video.url,
  };
}

/** "Video 3", or "Video" before it has a number. */
export function videoName(video: ChatVideoCard, intl: IntlShape): string {
  return video.videoN
    ? intl.formatMessage({ id: "ai_video.chat.video_n", defaultMessage: "Video {n}" }, { n: video.videoN })
    : intl.formatMessage({ id: "ai_video.chat.video", defaultMessage: "Video" });
}

/** The model, length, shape and quality: "Grok Imagine · 3 s · Tall 9:16 · 480p". */
export function videoSpecs(video: ChatVideoCard, catalogue: AiVideoModels | null, intl: IntlShape): string {
  if (isVideoEdit(video.model)) {  // the user's own clips edited: what it is and how long, no model
    return [videoEditLabel(video.referenceVideos, intl),
      intl.formatMessage({ id: "ai_video.chat.seconds", defaultMessage: "{n} s" }, { n: video.durationS })].join(" · ");
  }
  return [videoModelLabel(video.model, catalogue), ...videoSpecParts(video, catalogue, intl)].filter(Boolean).join(" · ");
}

/** The length, shape, quality and sound, each on its own: ["4 s", "Tall 9:16", "720p", "Sound"]. */
export function videoSpecParts(
  video: Pick<ChatVideoCard, "model" | "durationS" | "aspect" | "resolution" | "sound">,
  catalogue: AiVideoModels | null,
  intl: IntlShape,
  /** Say the sound either way (a confirm card's chips): "No sound" when off, "Sound" when the model always has it. */
  { full = false }: { full?: boolean } = {},
): string[] {
  const model = catalogue?.models.find((m) => m.id === video.model);
  const seconds = intl.formatMessage({ id: "ai_video.chat.seconds", defaultMessage: "{n} s" }, { n: video.durationS });
  const hasSound = model?.sound === "always" || (model?.sound === "optional" && video.sound);
  const sound = hasSound && (full || model?.sound === "optional")
    ? intl.formatMessage({ id: "ai_video.chat.with_sound", defaultMessage: "Sound" })
    : full && model?.sound === "optional"
      ? intl.formatMessage({ id: "ai_video.chat.no_sound", defaultMessage: "No sound" })
      : null;
  return [seconds, aiVideoAspectLabel(video.aspect, intl), video.resolution, sound].filter((p): p is string => !!p);
}

/** A card's library audio, every one, as the window's Audio tiles take them (each file read from Media by id). */
function audioPicks(audios: ChatVideoCard["referenceAudios"]): AiVideoReferenceAudio[] {
  return (audios ?? []).filter((a) => a.kind === "library").map((a) => ({ id: a.id, url: a.url ?? null, name: a.name ?? "", seconds: a.seconds }));
}

/** A card's reference videos, every one, as the window's Reference tiles take them (each sent by its kind and id). */
export function referencePicks(references: ChatVideoCard["referenceVideos"]): AiVideoReference[] {
  return (references ?? []).flatMap((r) => (REFERENCE_KINDS.includes(r.kind as AiVideoReferenceRef["kind"])
    ? [{ id: r.id, kind: r.kind as AiVideoReferenceRef["kind"], url: r.url ?? null, seconds: r.seconds }]
    : []));
}

const REFERENCE_KINDS: AiVideoReferenceRef["kind"][] = ["library", "post_media", "chat_video"];

/** The start and end photos, then the reference photos (what is in the clip), small, each named in words. */

export function VideoFrames({ video, testId, only }: { video: ChatVideoCard; testId: string; only?: "frames" | "reference_photos" }) {
  const intl = useIntl();
  const framesOnly = only === "reference_photos" ? [] : [video.startFrame, video.endFrame].filter((f): f is ChatVideoFrame => !!f);
  const frames = [...framesOnly, ...(only === "frames" ? [] : video.referencePhotos ?? [])];
  if (frames.length === 0) return null;
  const name = (frame: ChatVideoFrame, index: number) => {
    // An element's photo by the element's name ("Anna in the video"), where the chat gave it no number.
    const place = index - framesOnly.length + 1;
    const owner = place > 0 && !frame.n ? video.elementMap?.find((e) => e.photos.includes(place)) : undefined;
    const photo = owner ? owner.name : frame.n
      ? intl.formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: frame.n })
      : intl.formatMessage({ id: "chat.attach.photo", defaultMessage: "Photo" });
    if (index >= framesOnly.length) {
      return intl.formatMessage({ id: "ai_video.chat.in_video", defaultMessage: "{photo} in the video" }, { photo });
    }
    return index === 0 && video.startFrame
      ? intl.formatMessage({ id: "ai_video.chat.starts_from", defaultMessage: "Starts from {photo}" }, { photo })
      : intl.formatMessage({ id: "ai_video.chat.ends_on", defaultMessage: "Ends on {photo}" }, { photo });
  };
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1.5" data-testid={testId}>
      {frames.map((frame, index) => (
        // Its name beside it in words: the badge alone ("2", the chat's number) read as a count.
        <li key={`${frame.id}-${index}`} className="flex items-center gap-2" data-role={index >= framesOnly.length ? "reference_photo" : "frame"}>
        <span className="relative size-12 shrink-0 overflow-hidden rounded-lg border border-line2 bg-panel">
          {frame.url ? (
            <Hint content={name(frame, index)}>
              {/* eslint-disable-next-line @next/next/no-img-element -- a stored photo, shown as it is */}
              <img src={frame.url} alt={name(frame, index)} className="size-full object-cover" />
            </Hint>
          ) : (
            <span className="sr-only">{name(frame, index)}</span>
          )}
          {frame.n ? (
            <span className="pointer-events-none absolute bottom-0.5 left-0.5 rounded-[4px] bg-background/90 px-1 font-mono text-[9px] leading-4 text-ink" aria-hidden>
              {frame.n}
            </span>
          ) : null}
        </span>
        <span className="text-xs text-dim" aria-hidden>{name(frame, index)}</span>
        </li>
      ))}
    </ul>
  );
}

/** A video card's input photo as the dialog takes it back. */
function pickedPhoto(frame: ChatVideoFrame | null) {
  return frame ? { ref: { kind: frame.kind, id: frame.id }, url: frame.url } : null;
}

/** The Generate video dialog, opened from a chat card with its inputs (Options…, Regenerate…). */
export function useVideoCardDialog({ video, actions, offerId, replaceMediaId, source }: {
  video: ChatVideoCard;
  actions?: VideoCardActions;
  /** An offer's Options…: its Generate spends the offer. */
  offerId?: string | null;
  /** A post's Regenerate…: the new video takes this one's place. */
  replaceMediaId?: string | null;
  source: AiVideoSource;
}) {
  const [open, setOpen] = useState(false);
  // Mounted from its first open and kept while closed, so a video still being made lands;
  // a new one (its inputs again) once the last one was delivered.
  const [mountKey, setMountKey] = useState<number | null>(null);
  const [delivered, setDelivered] = useState(false);
  // The offer's video was made: a window opened after it starts a new video, never the spent offer.
  const [offerSpent, setOfferSpent] = useState(false);
  const offer = offerSpent ? null : offerId ?? null;
  const openDialog = () => {
    if (mountKey === null || delivered) {
      setMountKey((k) => (k ?? 0) + 1);
      setDelivered(false);
    }
    setOpen(true);
  };
  const prefill: AiVideoPrefill = {
    prompt: video.prompt, model: video.model, aspect: video.aspect,
    duration: video.durationS, resolution: video.resolution, sound: video.sound,
    startPhoto: pickedPhoto(video.startFrame), endPhoto: pickedPhoto(video.endFrame),
    referencePhotos: (video.referencePhotos ?? []).flatMap((frame) => pickedPhoto(frame) ?? []),
    references: referencePicks(video.referenceVideos),
    referenceAudios: audioPicks(video.referenceAudios),
    replaceMediaId: replaceMediaId ?? null, source,
  };
  const onPost = video.target === "post" && (!!video.postId || !!video.sessionPostId);
  const dialog = actions && mountKey !== null ? (
    <AiVideoDialog
      key={mountKey}
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        // Where its click stands is the session's: the card reads it and follows it.
        if (!next) actions.reload();
      }}
      source={source}
      prefill={prefill}
      withVariants={false}
      target={(onPost
        ? {
          kind: "post",
          ensurePostId: async () => {
            const id = await videoPostId(video, actions.sessionId);
            if (!id) throw new Error("video card has no post");
            return id;
          },
          offerId: offer,
        }
        : { kind: "chat", sessionId: actions.sessionId, offerId: offer }) satisfies AiVideoDialogTarget}
      onGenerated={() => {
        setOfferSpent(true);
        setDelivered(true);
        actions.reload();
      }}
    />
  ) : null;
  return { openDialog, dialog };
}

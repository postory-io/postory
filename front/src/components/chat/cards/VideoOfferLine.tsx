"use client";

import { Clapperboard, ImagePlus, Loader2, RotateCcw, Scissors, Brush } from "lucide-react";
import { LimitWallButton } from "@/components/billing/plans/LimitWallButton";
import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { TrialNote, useTrialRefuses } from "@/components/billing/plans/TrialNote";
import { RiHdLine } from "@/components/ui/reactIconsSubset";
import { useIntl } from "react-intl";

import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { useCreditReturnPath } from "@/components/billing/CreditReturnScope";
import { videoGenerateLabel, VideoOfferMade, videoMakeWithLabel, videoTryAgainLabel, videoUpscaleOfferLabel } from "@/components/chat/cards/videoCardPrice";
import { aiVideoFailureText, isVideoChange, isVideoEdit, isVideoUpscale, peopleVideoModel, videoEditSources } from "@/components/media/aiVideoText";
import { aiVideoPrice, referenceSeconds, choiceFor } from "@/components/media/useAiVideoForm";
import { useAiVideoGeneration } from "@/components/media/useAiVideoGeneration";
import { Button } from "@/components/ui/button";
import { Hint } from "@/components/ui/tooltip";
import { creditShortHint } from "@/components/billing/creditShortfall";
import { cn } from "@/lib/utils";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import type { ActionCard } from "@/types/session";

import { EMPTY_VIDEO, useVideoCardDialog, VideoFrames, videoMakingProps, VideoProgress, videoSpecs, type VideoCardActions } from "./videoCardParts";
import { cardLimits, useVideoCardRun, videoRunning, type VideoCardOverride } from "./videoCardRun";
import { realPersonFill, sceneModel, VIDEO_CHOICE_CODES, videoChoiceFill, videoChoiceText, type VideoChoiceWay } from "./videoCardFills";
import { retiredCardSwitch } from "./videoCardRetired";
import { VideoConfirmOffer } from "./VideoConfirmOffer";
import { VideoResultCard } from "./VideoResultCard";

interface VideoOfferLineProps {
  card: ActionCard;
  /** The board's posts in order (their numbers), for where the video goes. */
  postIds?: readonly string[];
  /** A turn is running: nothing starts now. */
  disabled?: boolean;
  /** What the card can do; none: a read-only view. */
  actions?: VideoCardActions;
  /** It can still be started: the newest reply's, or `newestVideoOffers`; an older one shows where it stands. */
  live?: boolean;
}

const LINK = "tap-target shrink-0 text-[11px] text-spot-text hover:underline disabled:opacity-50";

/** Failures a second press of the same inputs may get past (nothing was charged). */
// provider_error / storage_unavailable: OpenRouter's 5xx or 429 at the submit, the store — the back's own retryable ones
// (pipeline._RETRYABLE, part 2 failed on a 520 with no Try again).
const RETRYABLE: ReadonlySet<string> = new Set(["timeout", "provider_error", "storage_unavailable", "provider_unavailable", "queue_unavailable", "internal_error", "provider_failed", "output_flagged", "start_failed"]);

/**
 * A reply's video offer: what it will make — the words, the start photo,
 * where it goes, the model, length, shape and quality — with "Generate · up to N credits"
 * (a video always waits for this click: it costs more than an image) and "Options…", the
 * Generate video dialog with these inputs. After the click the line follows it: "Making
 * your video · usually about 4 min" with its step, then "Made", the video its own card below; a
 * failure says why by its code (nothing was charged), a real-person refusal offers the
 * same video with the catalogue's people model in one click. A card naming a retired model is set to its
 * replacement, said on it (`retiredCardSwitch`), and starts only on Generate.
 */
export function VideoOfferLine(props: VideoOfferLineProps) {
  const { card, actions } = props;
  const { openDialog, dialog } = useVideoCardDialog({
    video: card.video ?? EMPTY_VIDEO, actions, offerId: card.offerId, source: "chat_offer",
  });
  // The Options… window sits beside whatever the card shows, at one place in the tree: made from
  // there, the card turns into the result card and the window stays open on its made state until
  // Done — it portals, so it adds nothing to the layout.
  return <>{card.video ? <VideoOfferBody {...props} openDialog={openDialog} /> : null}{dialog}</>;
}

function VideoOfferBody({ card, postIds = [], disabled = false, actions, live = false, openDialog }: VideoOfferLineProps & { openDialog: () => void }) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const { openBuyCredits } = useBuyCredits();
  const returnPath = useCreditReturnPath();
  const balance = useOptionalCalendarGate()?.creditBalance ?? null;
  const { catalogue } = useAiVideoGeneration(true);
  const refusedOnTrial = useTrialRefuses("video");
  const { generation, startedAt, run, start } = useVideoCardRun(card.video?.generation ?? null, actions?.reload);
  if (!card.video) return null;
  // A retired model's card is its replacement's: a changed setting said here, priced on it.
  const switched = card.video.generation?.status === "succeeded" ? null : retiredCardSwitch(card.video, catalogue, intl);
  const video = switched?.video ?? card.video;
  // An old try on the retired model priced it, not the replacement.
  const ownPrice = generation && !(switched && (generation.model ?? switched.from) === switched.from) ? generation.priceCredits : 0;
  const price = ownPrice || video.priceCredits;
  // The trial refuses this price at the press: said on the card first, in place of the credits line.
  const trialRefuses = refusedOnTrial(price);
  const short = !trialRefuses && typeof balance === "number" && balance < price;
  const postNumber = video.target === "post" && video.sessionPostId ? postIds.indexOf(video.sessionPostId) + 1 : 0;
  const where = video.target === "post"
    ? postNumber > 0
      ? formatMessage({ id: "ai_video.chat.for_post", defaultMessage: "For post {n}" }, { n: postNumber })
      : formatMessage({ id: "ai_video.chat.for_a_post", defaultMessage: "For a post" })
    : formatMessage({ id: "ai_video.chat.here", defaultMessage: "Here in the chat" });
  const words = video.prompt || "";

  const running = videoRunning(generation);
  const made = generation?.status === "succeeded" ? generation : null;
  // Made: the offer is the video's card ("Video N", its player and buttons) — the server writes it no message of its own.
  if (made && card.video.generation?.status === "succeeded" && video.chatAttachmentId) {
    return <VideoResultCard card={card} disabled={disabled} actions={actions} />;
  }
  // A costly model (its card's `confirm_first`): the exact prompt and settings to check first, Generate or Edit.
  if (video.confirm) {
    return (
      <VideoConfirmOffer
        card={card} video={video} where={where} catalogue={catalogue} generation={generation} run={run} startedAt={startedAt}
        retired={switched ? { from: switched.from, notes: switched.notes } : null}
        start={start} actions={actions} live={live} disabled={disabled} balance={typeof balance === "number" ? balance : null}
        onBuyCredits={(needed) => openBuyCredits({ neededCredits: needed, returnPath })}
      />
    );
  }
  const failedCode = generation?.status === "failed" ? generation.errorCode ?? "internal_error" : null;
  const refusedCode = run.kind === "refused" ? run.code : null;
  const reason = refusedCode ?? failedCode;
  const starting = run.kind === "starting";
  // An edit of the user's own clips starts with the chat's reply and is made by no model: nothing to press or set.
  const edit = isVideoEdit(video.model);
  // A 1080p copy starts with the chat's reply too: its upscaler and price are on the card, nothing to set.
  const upscaled = isVideoUpscale(video.model, catalogue);
  // But a long clip's, made in parts, waits for the yes: its button is the yes, as a word in the chat is.
  const upscaler = catalogue?.upscalers?.find((u) => u.id === video.model)?.key ?? null;
  // So does a Change of a clip: its words, model and price are the card's.
  const changed = isVideoChange(video.model, catalogue);
  const canStart = !!actions && live && !running && !made && !starting && !edit && !upscaled && !changed;
  const canUpscale = !!actions && live && upscaled && !!upscaler && !running && !made && (!reason || RETRYABLE.has(reason) || refusedCode !== null);
  const offerAgain = canStart && (!reason || RETRYABLE.has(reason) || refusedCode !== null);

  // The model refused a real person: the same video with the model that takes one and everything the clip carries, its
  // nearest shape and length.
  const people = reason === "real_person_refused" ? peopleVideoModel(catalogue, { photos: video.referencePhotos?.length, videos: video.referenceVideos?.length, audios: video.referenceAudios?.length }) : null;
  // Or the person drawn first from words on Seedream, put in the composer.
  const personFill = reason === "real_person_refused" && actions?.compose ? realPersonFill(video, intl) : null;
  const peopleChoice = people ? choiceFor(people, { aspect: video.aspect, duration: video.durationS, resolution: video.resolution, sound: video.sound }) : null;
  const peoplePrice = people && peopleChoice ? aiVideoPrice(people, peopleChoice, !!video.startFrame, referenceSeconds(video.referenceVideos ?? [])) : null;
  const peopleOverride: VideoCardOverride | null = people && peopleChoice ? {
    model: people.id, aspect: peopleChoice.aspect, durationS: peopleChoice.duration, resolution: peopleChoice.resolution, sound: peopleChoice.sound,
    endFrame: people.frames.includes("last_frame") ? video.endFrame : null,
  } : null;

  // A photo for the scene the model can't take: its two ways, each put in the composer to send.
  const choose = reason && VIDEO_CHOICE_CODES.has(reason) && actions?.compose && (video.referencePhotos ?? []).length > 0
    ? (way: VideoChoiceWay) => {
      const fill = videoChoiceFill(video, way, catalogue, intl)
      if (fill) actions.compose?.(fill)
    }
    : null;
  const scene = choose ? sceneModel(video, catalogue) : null;

  const buyCredits = (
    <button
      type="button"
      data-testid="video-offer-buy-credits"
      onClick={() => openBuyCredits({ neededCredits: Math.max(1, Math.ceil(price - (typeof balance === "number" ? balance : 0))), returnPath })}
      className={LINK}
    >
      <NextStepLabel />
    </button>
  );

  const press = (override?: VideoCardOverride | null) => {
    if (!actions) return;
    void start({ video, sessionId: actions.sessionId, offerId: card.offerId ?? null, override });
  };
  const upscale = () => {
    if (!actions || !upscaler) return;
    void start({ video, sessionId: actions.sessionId, offerId: card.offerId ?? null, upscaler });
  };

  return (
    <div data-testid="action-video-offer" data-status={made ? "made" : running ? "running" : reason ? "failed" : "offer"} className={cn("flex w-full flex-col gap-2 py-1", !running && "max-w-[88%]")}>
      {words && (
        <p className="flex min-w-0 items-start gap-2 text-sm text-ink">
          <Clapperboard className="mt-0.5 size-3.5 shrink-0 text-faint" aria-hidden />
          <Hint content={words} clipped>
            <span className="line-clamp-3 min-w-0" data-testid="video-offer-prompt">{words}</span>
          </Hint>
        </p>
      )}
      {upscaled && video.referenceVideos.length > 0 && (
        <p className="flex min-w-0 items-start gap-2 text-sm text-ink" data-testid="video-offer-upscale-source">
          <RiHdLine className="mt-0.5 size-3.5 shrink-0 text-faint" aria-hidden />
          <span className="min-w-0">
            {formatMessage({ id: "ai_video.upscale.from_video", defaultMessage: "{video} in 1080p" }, { video: videoEditSources(video.referenceVideos.slice(0, 1), intl) })}
          </span>
        </p>
      )}
      {changed && video.referenceVideos.length > 0 && (
        <p className="flex min-w-0 items-start gap-2 text-sm text-ink" data-testid="video-offer-change-source">
          <Brush className="mt-0.5 size-3.5 shrink-0 text-faint" aria-hidden />
          <span className="min-w-0">
            {formatMessage({ id: "ai_video.change.from_video", defaultMessage: "Change to {video}" }, { video: videoEditSources(video.referenceVideos.slice(0, 1), intl) })}
          </span>
        </p>
      )}
      {edit && video.referenceVideos.length > 0 && (
        <p className="flex min-w-0 items-start gap-2 text-sm text-ink" data-testid="video-offer-sources">
          <Scissors className="mt-0.5 size-3.5 shrink-0 text-faint" aria-hidden />
          <span className="min-w-0">
            {formatMessage({ id: "ai_video.edit.made_from", defaultMessage: "From {sources}" }, { sources: videoEditSources(video.referenceVideos, intl) })}
          </span>
        </p>
      )}
      <VideoFrames video={video} testId="video-offer-frames" />
      <span className="text-[12.5px] text-dim" data-testid="video-offer-where">
        {[where, videoSpecs(video, catalogue, intl)].filter(Boolean).join(" · ")}
      </span>
      {canStart && switched?.notes.map((line) => (
        <p key={line} className="text-xs text-dim" data-testid="video-offer-retired">{line}</p>
      ))}

      {running && generation ? (
        <VideoProgress status={generation.status} startedAt={startedAt} testId="video-offer-running" photoUrl={video.startFrame?.url} {...videoMakingProps(video, generation, catalogue)} />
      ) : made ? (
        <VideoOfferMade credits={made.creditsCharged} />
      ) : null}

      <div aria-live="polite" className="text-xs empty:hidden">
        {reason ? (
          <p className="text-destructive" data-testid="video-offer-failed">{choose ? videoChoiceText(reason, intl) : aiVideoFailureText(reason, intl, { model: generation?.model ?? video.model, catalogue, ...cardLimits(run, generation) })}</p>
        ) : (canStart || canUpscale) && short ? (
          <p className="text-dim" data-testid="video-offer-short">
            {formatMessage({ id: "ai_video.chat.short", defaultMessage: "Not enough credits for this video." })}
          </p>
        ) : null}
      </div>

      {trialRefuses && (canStart || canUpscale) && !reason && <TrialNote kind="video" price={price} />}

      {choose && (
        <span className="flex flex-wrap items-center gap-2" data-testid="video-offer-choice">
          <Button type="button" size="sm" variant="outline" data-testid="video-offer-draw-first" disabled={disabled} onClick={() => choose("draw")}>
            <ImagePlus className="size-3.5" aria-hidden />
            {video.startFrame || video.endFrame
              ? formatMessage({ id: "ai_video.choice.draw", defaultMessage: "Draw the start frame first" })
              : formatMessage({ id: "ai_video.choice.draw_scene", defaultMessage: "Draw a picture first" })}
          </Button>
          {scene && (
            <Button type="button" size="sm" variant="outline" data-testid="video-offer-scene" disabled={disabled} onClick={() => choose("scene")}>
              <Clapperboard className="size-3.5" aria-hidden />
              {formatMessage({ id: "ai_video.choice.scene", defaultMessage: "Make it on {model}" }, { model: scene.label })}
            </Button>
          )}
        </span>
      )}

      {canUpscale && (
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <Hint content={trialRefuses ? undefined : creditShortHint(intl, price, balance)}>
            <Button type="button" size="sm" variant={reason ? "outline" : "accent"} data-testid="video-offer-upscale" disabled={disabled || starting || short || trialRefuses} onClick={upscale}>
              {starting ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : reason ? <RotateCcw className="size-3.5" aria-hidden /> : <RiHdLine className="size-3.5" aria-hidden />}
              {reason
                ? videoTryAgainLabel(price, intl)
                : videoUpscaleOfferLabel(price, intl)}
            </Button>
          </Hint>
          {short && buyCredits}
        </span>
      )}

      {(canStart || (starting && !upscaled)) && !choose && (
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          {personFill && (
            <Button type="button" size="sm" variant="outline" data-testid="video-offer-draw-person" disabled={disabled || starting} onClick={() => actions?.compose?.(personFill)}>
              <ImagePlus className="size-3.5" aria-hidden />
              {formatMessage({ id: "ai_video.choice.draw_person", defaultMessage: "Create the character from words" })}
            </Button>
          )}
          {peopleOverride && peoplePrice !== null && people ? (
            <Hint content={creditShortHint(intl, peoplePrice, balance)}>
              <Button type="button" size="sm" variant="accent" data-testid="video-offer-people" disabled={disabled || starting || (typeof balance === "number" && balance < peoplePrice)} onClick={() => press(peopleOverride)}>
                {starting ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Clapperboard className="size-3.5" aria-hidden />}
                {videoMakeWithLabel(people.label, peoplePrice, intl)}
              </Button>
            </Hint>
          ) : (offerAgain || starting) && (
            <Hint content={trialRefuses ? undefined : creditShortHint(intl, price, balance)}>
              <Button type="button" size="sm" variant={reason ? "outline" : "accent"} data-testid="video-offer-generate" disabled={disabled || starting || short || trialRefuses} onClick={() => press()}>
                {starting ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : reason ? <RotateCcw className="size-3.5" aria-hidden /> : <Clapperboard className="size-3.5" aria-hidden />}
                {reason
                  ? videoTryAgainLabel(price, intl)
                  : videoGenerateLabel(price, intl)}
              </Button>
            </Hint>
          )}
          <button type="button" data-testid="video-offer-options" disabled={disabled || starting} className={LINK} onClick={openDialog}>
            {formatMessage({ id: "ai_video.chat.options", defaultMessage: "Options…" })}
          </button>
          {short && buyCredits}
        </span>
      )}
      {/* A card started with the chat's reply (an edit, a 1080p copy, a change) has no start button: refused for
          credits, the link to buy them is its own line. */}
      {!canStart && !canUpscale && !starting && reason === "credit_limit" && <span>{buyCredits}</span>}
      {/* A limit of the free trial or of the plan: the button that gets past it, on the card that was refused. */}
      {!starting && !running && !made && (reason === "trial_limit" || reason === "plan_limit") && (
        <span><LimitWallButton code={reason} className={LINK} testId="video-offer-start-plan" /></span>
      )}
    </div>
  );
}

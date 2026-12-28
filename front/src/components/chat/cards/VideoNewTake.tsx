"use client";

import { useEffect, useRef } from "react";
import { useIntl, type IntlShape } from "react-intl";

import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { useCreditReturnPath } from "@/components/billing/CreditReturnScope";
import { currentVideoModel } from "@/components/media/aiVideoText";
import { aiVideoPrice, choiceFor, referenceSeconds } from "@/components/media/useAiVideoForm";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import type { AiVideoModels } from "@/services/aiVideos";
import type { ChatVideoCard } from "@/types/session";

import { videoName, type VideoCardActions } from "./videoCardParts";
import { retiredCardSwitch } from "./videoCardRetired";
import { showNewest, useVideoCardRun } from "./videoCardRun";
import { VideoConfirmOffer } from "./VideoConfirmOffer";
import { livingRefs, refsOf, withRefs } from "./videoOfferRefs";

/** The card a started take gets at the chat's end. */
const TAKE_CARD = '[data-testid="action-video-offer"][data-confirm="true"]';

/**
 * A made video as the card of its next take: the prompt its model got, its settings and everything it was made from —
 * less the files gone since and on a retired model's replacement, both said. A post's video is replaced where it stands;
 * off its post, the new one comes to the chat. Null while no model of the catalogue can make it.
 */
export function newTakeOf(made: ChatVideoCard, catalogue: AiVideoModels | null, intl: IntlShape): { video: ChatVideoCard; notes: string[] } | null {
  if (!catalogue) return null;
  const { refs, gone } = livingRefs(refsOf(made));
  const continued = made.continueVideo?.url ? made.continueVideo : null;
  const lost = gone + (made.continueVideo && !continued && !made.referenceVideos.some((r) => r.id === made.continueVideo?.id) ? 1 : 0);
  const place = made.target === "post"
    ? made.placedOn.find((p) => p.sessionPostId === made.sessionPostId && p.mediaId) ?? made.placedOn.find((p) => p.mediaId) ?? null
    : null;
  const kept: ChatVideoCard = {
    ...withRefs(made, refs), continueVideo: continued, confirm: true, sentPrompt: made.sentPrompt || made.prompt, leftOut: [], generation: null,
    ...(place
      ? { sessionPostId: place.sessionPostId, postId: place.sessionPostId === made.sessionPostId ? made.postId : null, replaceMediaId: place.mediaId }
      : { target: "chat" as const, sessionPostId: null, postId: null, replaceMediaId: null }),
  };
  const switched = retiredCardSwitch(kept, catalogue, intl);
  const video = switched?.video ?? kept;
  const model = currentVideoModel(video.model, catalogue)?.model ?? catalogue.models.find((m) => m.id === catalogue.default_model);
  if (!model) return null;
  const choice = choiceFor(model, { aspect: video.aspect, duration: video.durationS, resolution: video.resolution, sound: video.sound });
  return {
    video: {
      ...video, model: model.id, aspect: choice.aspect, durationS: choice.duration, resolution: choice.resolution, sound: choice.sound,
      priceCredits: aiVideoPrice(model, choice, !!video.startFrame, referenceSeconds(video.referenceVideos)) ?? video.priceCredits,
    },
    notes: [
      ...(switched?.notes ?? []),
      ...(lost ? [intl.formatMessage(
        { id: "media_edit.inputs_gone", defaultMessage: "{count, plural, one {# file it was made from is gone and was left out.} other {# files it was made from are gone and were left out.}}" },
        { count: lost },
      )] : []),
    ],
  };
}

/**
 * A made video's Edit: the card it was generated from, open again under it with the original files,
 * voice and prompt — never the finished copy as its own reference. Generate starts a new video whose card goes to the
 * chat's end at once; this one closes.
 */
export function VideoNewTake({ made, take, catalogue, actions, disabled }: {
  made: ChatVideoCard;
  take: { video: ChatVideoCard; notes: string[] };
  catalogue: AiVideoModels | null;
  actions: VideoCardActions;
  disabled: boolean;
}) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const { openBuyCredits } = useBuyCredits();
  const returnPath = useCreditReturnPath();
  const balance = useOptionalCalendarGate()?.creditBalance ?? null;
  const { generation, startedAt, run, start } = useVideoCardRun(null);
  const { video, notes } = take;
  const close = () => actions.closeEdit?.();
  // Started: its own card, at the chat's end, follows it from here.
  const started = useRef(false);
  useEffect(() => {
    if (!generation || started.current) return;
    started.current = true;
    showNewest(TAKE_CARD);
    actions.reload();
    actions.closeEdit?.();
  }, [generation, actions]);
  const place = video.target === "post" ? made.placedOn.find((p) => p.sessionPostId === video.sessionPostId)?.number : null;
  return (
    <VideoConfirmOffer
      card={{ kind: "video_offer", offerId: null } as Parameters<typeof VideoConfirmOffer>[0]["card"]}
      video={video}
      where={video.target !== "post" ? formatMessage({ id: "ai_video.chat.here", defaultMessage: "Here in the chat" })
        : place ? formatMessage({ id: "ai_video.chat.for_post", defaultMessage: "For post {n}" }, { n: place })
          : formatMessage({ id: "ai_video.chat.for_a_post", defaultMessage: "For a post" })}
      catalogue={catalogue} generation={generation} run={run} startedAt={startedAt} start={start} actions={actions} live disabled={disabled}
      balance={typeof balance === "number" ? balance : null}
      onBuyCredits={(needed) => openBuyCredits({ neededCredits: needed, returnPath })}
      take={{ title: formatMessage({ id: "ai_video.confirm.new_take", defaultMessage: "New version of {video}" }, { video: videoName(made, intl) }), notes, onClose: close }}
    />
  );
}

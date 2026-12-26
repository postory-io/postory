"use client";

import { Loader2 } from "lucide-react";
import { useRef, useState } from "react";
import { useIntl } from "react-intl";

import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { useCreditReturnPath } from "@/components/billing/CreditReturnScope";
import { referenceCount } from "@/components/elements/elementReferences";
import { elementTokens } from "@/components/elements/elementTokens";
import { useElementImages } from "@/components/elements/useElementImages";
import { useChatPosts } from "@/components/chat/attachments/ChatPostsContext";
import { SettingsPanel } from "@/components/chat/composer/settings";
import { PANEL_WIDE_WIDTH } from "@/components/chat/modelSections";
import { whereOptions, whereTarget, whereValue } from "@/components/chat/imageMode/imageWhere";
import { captureAiImageOpened } from "@/components/media/aiImageAnalytics";
import { AiImageSettings } from "@/components/media/AiImageSettings";
import { aiImageGenerateLabel, ImageOfferMade } from "@/components/chat/cards/imageCardCharge";
import { aiImageAspectLabel, aiImageCheckingText, aiImageFailureText, aiImageTooManyText } from "@/components/media/aiImageText";
import { hasModelColumns } from "@/components/media/imageModelSections";
import { imageTurnRefusalText } from "@/components/media/imageTurnRefusal";
import { useSubscriptionNameOf } from "@/hooks/useLocalAiProviders";
import { aiImagePrice, DEFAULT_MAX_PHOTOS, resolutionFor } from "@/components/media/useAiImageForm";
import { useAiImageModels } from "@/components/media/useAiImageModels";
import { Button } from "@/components/ui/button";
import { RiImageAiLine } from "@/components/ui/reactIconsSubset";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { useElements } from "@/hooks/useElements";
import { useRoomySide } from "@/hooks/useRoomySide";
import { MATCH_ASPECT } from "@/services/aiImages";
import type { ActionCard } from "@/types/session";

import { imageOfferPhotos, imageOfferTarget, type ImageOfferChoice } from "./imageOfferTurns";
import { Hint } from "@/components/ui/tooltip";
import { creditShortHint } from "@/components/billing/creditShortfall";

/** What an image offer's Generate does (none: a read-only view, nothing to press). */
export interface ImageOfferActions {
  /** Generate: sends the card's image turn with Options…' choice; a refusal is thrown back and said on the card. */
  generate: (card: ActionCard, choice: ImageOfferChoice) => Promise<void>;
}

interface ImageOfferLineProps {
  card: ActionCard;
  /** The board's posts in order (their numbers), for where the image goes. */
  postIds?: readonly string[];
  /** A turn is running: nothing starts now. */
  disabled?: boolean;
  actions?: ImageOfferActions;
}

const ASPECTS = ["1:1", "4:5", "9:16", "16:9"];

const LINK = "tap-target shrink-0 text-[11px] text-spot-text hover:underline disabled:opacity-50";

/**
 * A reply's image offer: what it will make — the prompt, the photos it
 * starts from, where it goes (a post, in the place of its image, or the chat), the
 * model, shape and resolution — with "Generate · up to N credits", which sends the image turn
 * (its result is that turn's own card), and "Options…", the image settings (model,
 * resolution, shape, where) for that Generate. Short of credits, Generate waits and Buy credits opens the packs.
 * After a click the card says where its image stands (the session's `generation`
 * for this offer); nothing here generates.
 */
export function ImageOfferLine({ card, postIds = [], disabled = false, actions }: ImageOfferLineProps) {
  const intl = useIntl();
  const subscriptionNameOf = useSubscriptionNameOf();
  const { formatMessage } = intl;
  const { openBuyCredits } = useBuyCredits();
  const returnPath = useCreditReturnPath();
  const balance = useOptionalCalendarGate()?.creditBalance ?? null;
  const models = useAiImageModels(!!card.model);
  const chatPosts = useChatPosts()?.posts ?? null;
  // Options…: the settings the next Generate uses; the prompt and photos stay the card's.
  const [choice, setChoice] = useState<ImageOfferChoice>({});
  const [optionsOpen, setOptionsOpen] = useState(false);
  const { ref: triggerRef, side: panelSide, measure: measureSide } = useRoomySide();
  const modelId = choice.model ?? card.model ?? null;
  const pickedModel = models?.models.find((model) => model.id === modelId) ?? null;
  const modelLabel = pickedModel?.label ?? null;
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  /** This press's turn was accepted: the generation the card showed then (null: none). Its card under the
   * next reply shows the image; a newer generation reaching this offer speaks for itself (a failed one too). */
  const [sentOver, setSentOver] = useState<string | null | undefined>(undefined);
  const [refusal, setRefusal] = useState<string | null>(null);

  const target = choice.target ?? imageOfferTarget(card);
  const postNumber = target.kind === "post" ? postIds.indexOf(target.postId) + 1 : 0;
  const postGone = target.kind === "post" && postNumber === 0;
  const cardTarget = imageOfferTarget(card);
  const replaces = target.kind === "post" && !!card.replaceMediaId && cardTarget.kind === "post" && cardTarget.postId === target.postId;
  const photos = imageOfferPhotos(card, postIds);
  const withPhotos = (card.references ?? []).length > 0;
  // The prompt's elements pictures are references too: read only when it names an item.
  const elementRefs = useElementImages(card.prompt, useElements({ enabled: !!actions && elementTokens(card.prompt ?? "").length > 0 }));
  const referenced = referenceCount(card.references ?? [], elementRefs.images);
  const maxReferences = pickedModel?.max_references ?? DEFAULT_MAX_PHOTOS;
  const tooMany = elementRefs.images.length > 0 && referenced > maxReferences ? aiImageTooManyText(referenced, maxReferences, intl) : null;
  // The tier picked (Options…, else the card's), as the model in force draws it (its default when it lacks it).
  const pickedResolution = choice.resolution ?? card.resolution ?? null;
  const resolution = pickedModel ? resolutionFor(pickedModel, pickedResolution)?.id ?? null : pickedResolution;
  // The card's price is its model's at its tier; another model or tier chosen costs its own,
  // and elements pictures where it had no photos cost the price with photos.
  const price = choice.model || choice.resolution || (elementRefs.withPhotos && !withPhotos)
    ? (pickedModel ? aiImagePrice(pickedModel, withPhotos || elementRefs.withPhotos, resolution) : null)
    : card.priceCredits ?? null;
  const aspect = choice.aspect ?? card.aspect ?? null;
  const canGenerate = !!card.model && price !== null && !postGone;
  // Its price not known for sure: the server says when the credits do not cover it.
  const short = !elementRefs.checking && !elementRefs.unknown && typeof balance === "number" && price !== null && price > 0 && balance < price;

  const generation = card.generation ?? null;
  const drawing = !!generation && (generation.status === "queued" || generation.status === "running");
  const made = generation?.status === "succeeded" ? generation : null;
  const failedCode = generation?.status === "failed" ? generation.errorCode ?? "" : null;

  const where = target.kind === "chat"
    ? formatMessage({ id: "studio.card.image_offer_chat", defaultMessage: "Here in the chat" })
    : postGone
      ? formatMessage({ id: "studio.card.image_offer_post_gone", defaultMessage: "For a post that's no longer in this chat" })
      : replaces && card.replacePlace && card.replacePlace.count > 1
        ? formatMessage(
          { id: "studio.card.image_offer_replace_nth", defaultMessage: "Post {n} · replaces image {index} of {count}" },
          { n: postNumber, index: card.replacePlace.index, count: card.replacePlace.count },
        )
      : replaces
        ? formatMessage({ id: "studio.card.image_offer_replace", defaultMessage: "Post {n} · replaces its current image" }, { n: postNumber })
        : formatMessage({ id: "studio.card.image_offer_post", defaultMessage: "For post {n}" }, { n: postNumber });
  const meta = [where, modelLabel, aspect ? aiImageAspectLabel(aspect, intl) : null, resolution].filter(Boolean).join(" · ");
  const photoName = (n: number | null | undefined, post: number | null | undefined) => (n
    ? formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n })
    : post
      ? formatMessage({ id: "ai_image.photo_from_post_n", defaultMessage: "Image from post {n}" }, { n: post })
      : formatMessage({ id: "ai_image.photo_from_post", defaultMessage: "Post image" }));

  const generate = async () => {
    if (!actions || sendingRef.current) return;
    sendingRef.current = true;
    setSending(true);
    setRefusal(null);
    try {
      // A model chosen without its tier: the tier it draws for the pick, never one it lacks.
      await actions.generate(card, choice.model && resolution && resolution !== card.resolution ? { ...choice, resolution } : choice);
      setSentOver(card.generation?.id ?? null);
    } catch (err) {
      const asked = choice.model ?? modelId;
      setRefusal(imageTurnRefusalText(err, intl, asked, subscriptionNameOf(asked)));
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  // A click is under way or done: no Generate invites a second image (the result card has Regenerate).
  const pending = sentOver !== undefined && (generation?.id ?? null) === sentOver;
  const settled = !!made || drawing || pending;

  return (
    <div data-testid="action-image-offer" className="flex w-full max-w-[88%] flex-col gap-2 py-1">
      <p className="flex min-w-0 items-start gap-2 text-sm text-ink">
        <RiImageAiLine className="mt-0.5 size-3.5 shrink-0 text-faint" aria-hidden />
        <Hint content={card.prompt} clipped>
          <span className="line-clamp-3 min-w-0" data-testid="image-offer-prompt">
            {card.prompt}
          </span>
        </Hint>
      </p>
      {photos.length > 0 && (
        <ul className="flex flex-wrap gap-1.5" data-testid="image-offer-photos" aria-label={formatMessage({ id: "studio.card.image_offer_photos", defaultMessage: "Starts from" })}>
          {photos.map((photo) => {
            const name = photoName(photo.n, photo.post);
            return (
              <li key={photo.ref.id} className="relative size-12 shrink-0 overflow-hidden rounded-lg border border-line2 bg-panel" data-testid="image-offer-photo">
                {photo.url ? (
                  <Hint content={name}>
                    {/* eslint-disable-next-line @next/next/no-img-element -- a stored photo, shown as it is */}
                    <img src={photo.url} alt={name} className="size-full object-cover" />
                  </Hint>
                ) : (
                  <span className="sr-only">{name}</span>
                )}
                {photo.n ? (
                  <span className="pointer-events-none absolute bottom-0.5 left-0.5 rounded-[4px] bg-background/90 px-1 font-mono text-[9px] leading-4 text-ink" aria-hidden>
                    {photo.n}
                  </span>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      <span className="text-[12.5px] text-dim" data-testid="image-offer-where">{meta}</span>
      {/* With an element's pictures, how many of the model's references it fills: "3 of 9 reference photos". */}
      {elementRefs.images.length > 0 && !elementRefs.checking && !tooMany && !settled && (
        <span className="text-xs text-dim" data-testid="image-offer-reference-count">
          {formatMessage(
            { id: "ai_image.reference_count", defaultMessage: "{count} of {max} reference photos" },
            { count: referenced, max: maxReferences },
          )}
        </span>
      )}
      {made ? (
        <span className="flex items-center gap-3" data-testid="image-offer-done">
          {made.imageUrl && (
            // eslint-disable-next-line @next/next/no-img-element -- the generated image from storage
            <img src={made.imageUrl} alt="" className="size-12 shrink-0 rounded-lg border border-line2 object-cover" />
          )}
          <ImageOfferMade credits={made.creditsCharged} modelId={modelId} />
        </span>
      ) : settled ? (
        <p className="flex items-center gap-2 text-xs text-dim" data-testid="image-offer-sent">
          <Loader2 className="size-3.5 shrink-0 animate-spin" aria-hidden />
          {formatMessage({ id: "studio.card.image_offer_sent", defaultMessage: "Drawing — the image appears below." })}
        </p>
      ) : null}
      {actions && (
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          {canGenerate && !settled && (
            <Hint content={short ? creditShortHint(intl, price, balance) : null}>
            <Button
              type="button"
              size="sm"
              variant="accent"
              data-testid="image-offer-generate"
              disabled={disabled || sending || short || elementRefs.checking || !!tooMany}
              onClick={() => void generate()}
            >
              {sending || elementRefs.checking ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <RiImageAiLine className="size-3.5" aria-hidden />}
              {elementRefs.checking
                ? aiImageCheckingText(intl)
                : aiImageGenerateLabel(price as number, intl)}
            </Button>
            </Hint>
          )}
          {!settled && (
            <SettingsPanel
              title={formatMessage({ id: "chat.image_mode.settings_title", defaultMessage: "Image settings" })}
              open={optionsOpen}
              onOpenChange={(next) => {
                if (next) {
                  measureSide();
                  captureAiImageOpened("offer_options", "offer", withPhotos);
                }
                setOptionsOpen(next);
              }}
              side={panelSide}
              className={hasModelColumns(models?.models) ? PANEL_WIDE_WIDTH : undefined}
              data-testid="image-offer-settings"
              trigger={
                <button ref={triggerRef} type="button" data-testid="image-offer-options" disabled={disabled || sending} className={LINK}>
                  {formatMessage({ id: "studio.card.image_offer_options", defaultMessage: "Options…" })}
                </button>
              }
            >
                <AiImageSettings
                  models={models?.models ?? null}
                  modelId={modelId}
                  onModel={(model) => setChoice((prev) => ({ ...prev, model }))}
                  shapes={withPhotos ? [MATCH_ASPECT, ...(models?.aspects ?? ASPECTS)] : models?.aspects ?? ASPECTS}
                  shape={aspect && (aspect !== MATCH_ASPECT || withPhotos) ? aspect : "1:1"}
                  onShape={(next) => setChoice((prev) => ({ ...prev, aspect: next }))}
                  resolution={pickedModel ? {
                    options: pickedModel.resolutions ?? [],
                    value: resolution,
                    picked: pickedResolution,
                    onChange: (next) => setChoice((prev) => ({ ...prev, resolution: next })),
                  } : null}
                  where={chatPosts ? {
                    options: whereOptions(chatPosts, null, intl, false),
                    value: whereValue(target),
                    onChange: (value) => setChoice((prev) => ({ ...prev, target: whereTarget(value) ?? cardTarget })),
                  } : null}
                />
            </SettingsPanel>
          )}
          {canGenerate && !settled && short && (
            <button
              type="button"
              data-testid="image-offer-buy-credits"
              onClick={() => openBuyCredits({ neededCredits: Math.ceil((price as number) - (balance as number)), returnPath })}
              className={LINK}
            >
              <NextStepLabel />
            </button>
          )}
        </span>
      )}
      <div aria-live="polite" className="text-xs empty:hidden">
        {refusal ? (
          <p className="text-destructive" data-testid="image-offer-failed">{refusal}</p>
        ) : tooMany && actions && canGenerate && !settled ? (
          <p className="text-destructive" data-testid="image-offer-too-many">{tooMany}</p>
        ) : failedCode !== null && !pending ? (
          <p className="text-destructive" data-testid="image-offer-failed">{aiImageFailureText(failedCode, intl, undefined, modelId, subscriptionNameOf(modelId))}</p>
        ) : actions && canGenerate && !settled && short ? (
          <p className="text-dim" data-testid="image-offer-short">
            {formatMessage({ id: "studio.card.image_short", defaultMessage: "Not enough credits for this image." })}
          </p>
        ) : null}
      </div>
    </div>
  );
}

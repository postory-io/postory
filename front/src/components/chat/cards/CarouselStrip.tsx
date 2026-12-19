"use client";

import { useState } from "react";
import { Download, ImageOff, Loader2, RefreshCw, RotateCcw } from "lucide-react";
import { useIntl } from "react-intl";

import { ChatPhotoDialog, downloadPhoto } from "@/components/chat/attachments/ChatPhotoDialog";
import { useAddAsElement } from "@/components/elements/useAddAsElement";
import { ElementsIcon } from "@/components/layout/app-nav";
import { useAiImageModels } from "@/components/media/useAiImageModels";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ActionCard, ChatPhoto } from "@/types/session";

import { ImageDrawing } from "./ImageDrawing";
import { imageCardDetails } from "./imageCardDetails";
import type { ImageCardActions, SlideRetry } from "./ImageResultCard";
import { imageCardPhoto } from "./imageCardTurns";
import { CarouselCharged } from "@/components/chat/cards/imageCardCharge";

/** The slide cards of one reply, each deck as one group in the order its first slide came. */
export function carouselGroups(cards: readonly ActionCard[]): Map<string, ActionCard[]> {
  const groups = new Map<string, ActionCard[]>();
  for (const card of cards) {
    if (card.kind !== "image" || !card.carouselId || card.slide == null) continue;
    groups.set(card.carouselId, [...(groups.get(card.carouselId) ?? []), card]);
  }
  for (const [id, slides] of groups) groups.set(id, [...slides].sort((a, b) => (a.slide ?? 0) - (b.slide ?? 0)));
  return groups;
}

/**
 * Where a failed slide's Try again goes: before the deck's next slide still on
 * its post (its own place, never last), and which slide it is (`slideOf`, its alt the slide's words).
 * `slides`: the deck as it stands ({@link standingSlides}).
 */
export function slideRetryPlace(slides: readonly ActionCard[], card: ActionCard): SlideRetry {
  const at = slides.findIndex((other) => other === card || slideKey(other) === slideKey(card));
  const next = slides.slice(at + 1).find((other) => other.placed?.mediaId && !other.replacedOn);
  return { beforeMediaId: next?.placed?.mediaId ?? null, slideOf: card.generation?.id ?? null };
}

/**
 * A slide as it stands on its post: a later redo's or retry's image in its place
 * (`slideNow`) — what the strip shows and what its Edit, Regenerate and Download act on.
 */
export function standingSlide(card: ActionCard): ActionCard {
  const now = card.slideNow;
  if (!now || card.placed?.mediaId === now.mediaId) return card;
  return {
    ...card,
    chatPhotoId: now.chatPhotoId ?? card.chatPhotoId,
    photoN: now.photoN,
    generation: card.generation ? { ...card.generation, status: "succeeded", errorCode: null, imageUrl: now.imageUrl } : card.generation,
    placed: {
      sessionPostId: card.carouselPostId ?? card.placed?.sessionPostId ?? card.replacedOn?.sessionPostId ?? "",
      number: card.placed?.number ?? card.replacedOn?.number ?? null,
      mediaId: now.mediaId,
      replacedMediaId: null,
    },
    placedOn: undefined,
    replacesOn: undefined,
    replacedOn: null,
  };
}

/** The deck as it stands: each slide's image now, in the post's order (slides off the post after, in slide order). */
export function standingSlides(slides: readonly ActionCard[]): ActionCard[] {
  const place = (card: ActionCard) => card.slideNow?.position ?? Number.MAX_SAFE_INTEGER;
  return slides.map(standingSlide).sort((a, b) => place(a) - place(b) || (a.slide ?? 0) - (b.slide ?? 0));
}

interface CarouselStripProps {
  /** The deck's slide cards, in slide order. */
  slides: ActionCard[];
  disabled?: boolean;
  actions?: ImageCardActions;
}

/**
 * A carousel's slides under its reply as one strip: each slide small with its
 * number, where the deck is and what it cost; a pressed slide shows its own Edit, Regenerate
 * and Download (or Try again when it failed), the same requests as a single image's card.
 */
export function CarouselStrip({ slides: drawn, disabled = false, actions }: CarouselStripProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const [selected, setSelected] = useState<string | null>(null);
  // The slide open in the viewer, with its card: its prompt and settings beside it, as a single image's.
  const [viewing, setViewing] = useState<{ photo: ChatPhoto; card: ActionCard } | null>(null);
  // The deck as it stands on its post: a redo's image in its slide's place, the post's order.
  const slides = standingSlides(drawn);
  const models = useAiImageModels(slides.some((card) => !!card.model && card.generation?.status === "succeeded"));

  // A slide redone since ("redo slide 3") is replaced in its place: still the deck's slide on that post.
  const placed = slides.filter((card) => card.placed || card.replacedOn);
  const postNumber = slides.map((card) => card.placed?.number ?? card.replacedOn?.number).find(Boolean) ?? null;
  const where = postNumber
    ? placed.length === slides.length
      ? formatMessage({ id: "chat.image.on_post", defaultMessage: "On post {n}" }, { n: postNumber })
      : formatMessage({ id: "chat.carousel.on_post_some", defaultMessage: "{placed} of {count} on post {n}" }, { placed: placed.length, count: slides.length, n: postNumber })
    : null;
  const active = slides.find((card) => slideKey(card) === selected) ?? null;

  return (
    <div data-testid="action-carousel-strip" className="flex w-full max-w-[88%] flex-col gap-2 py-1">
      <div className="flex flex-wrap gap-2" role="group" aria-label={formatMessage({ id: "chat.carousel.slides", defaultMessage: "{count, plural, one {# slide} other {# slides}}" }, { count: slides.length })}>
        {slides.map((card, at) => (
          <SlideTile
            key={slideKey(card)}
            card={card}
            n={at + 1}
            pressed={slideKey(card) === selected}
            onPress={() => setSelected((now) => (now === slideKey(card) ? null : slideKey(card)))}
          />
        ))}
      </div>
      <p className="flex flex-wrap items-center gap-x-1.5 text-xs text-faint">
        <span className="text-dim" data-testid="carousel-strip-where">
          {[formatMessage({ id: "chat.carousel.slides", defaultMessage: "{count, plural, one {# slide} other {# slides}}" }, { count: slides.length }), where].filter(Boolean).join(" · ")}
        </span>
        <CarouselCharged slides={slides} />
      </p>
      {active && <SlideActions card={active} n={slides.indexOf(active) + 1} retryPlace={slideRetryPlace(slides, active)} disabled={disabled} actions={actions} onOpen={(photo) => setViewing({ photo, card: active })} />}
      <ChatPhotoDialog
        photo={viewing?.photo ?? null}
        onOpenChange={(next) => { if (!next) setViewing(null); }}
        onDelete={actions?.deletePhoto}
        deleteBlocked={disabled}
        inLibrary
        generated={viewing ? imageCardDetails(viewing.card, models) : undefined}
      />
    </div>
  );
}

function slideKey(card: ActionCard): string {
  return `${card.carouselId}-${card.slide}`;
}

/** One slide small (its shape: 4:5, 16:9 on X and Bluesky) with its place: its image, the dots while it draws, or a mark when it has none. */
function SlideTile({ card, n, pressed, onPress }: { card: ActionCard; n: number; pressed: boolean; onPress: () => void }) {
  const { formatMessage } = useIntl();
  const photo = imageCardPhoto(card);
  const status = card.generation?.status ?? null;
  const drawing = status === "queued" || status === "running";
  const wide = card.aspect === "16:9";
  return (
    <button
      type="button"
      onClick={onPress}
      aria-pressed={pressed}
      aria-label={formatMessage({ id: "chat.carousel.slide_n", defaultMessage: "Slide {n}" }, { n })}
      data-testid="carousel-strip-slide"
      data-status={status ?? "none"}
      className={cn(
        "relative shrink-0 cursor-pointer overflow-hidden rounded-xl bg-panel transition-shadow focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        wide ? "aspect-video w-[136px] sm:w-[164px]" : "aspect-[4/5] w-[76px] sm:w-[92px]",
        pressed && "ring-2 ring-spot-text",
      )}
    >
      {drawing ? (
        <ImageDrawing aspect={wide ? "16:9" : "4:5"} className="size-full" />
      ) : status === "succeeded" && photo?.url ? (
        // eslint-disable-next-line @next/next/no-img-element -- a generated chat photo from storage
        <img src={photo.url} alt="" className="size-full object-cover" />
      ) : (
        <span className="flex size-full items-center justify-center text-faint"><ImageOff className="size-4" aria-hidden /></span>
      )}
      <span aria-hidden className="absolute left-1 top-1 rounded-full bg-black/55 px-1 text-[10px] font-medium leading-[14px] text-white backdrop-blur-md">
        {n}
      </span>
    </button>
  );
}

/** The pressed slide's own buttons: Open, Edit, Regenerate…, Download; a failed one Try again…; one never started says so. */
function SlideActions({ card, n, retryPlace, disabled, actions, onOpen }: { card: ActionCard; n: number; retryPlace: SlideRetry; disabled: boolean; actions?: ImageCardActions; onOpen: (photo: ChatPhoto) => void }) {
  const { formatMessage } = useIntl();
  const photo = imageCardPhoto(card);
  const status = card.generation?.status ?? null;
  const name = formatMessage({ id: "chat.carousel.slide_n", defaultMessage: "Slide {n}" }, { n });
  const ghost = "text-dim hover:text-ink";
  const addAsElement = useAddAsElement("chat_media");
  return (
    <span className="-ml-2.5 flex flex-wrap items-center gap-1" data-testid="carousel-strip-actions">
      <span className="px-2.5 text-xs font-medium text-dim">{name}</span>
      {status === "succeeded" && photo?.url && (
        <>
          <Button type="button" size="sm" variant="ghost" className={ghost} data-testid="carousel-strip-open" onClick={() => onOpen(photo)}>
            {formatMessage({ id: "chat.carousel.open", defaultMessage: "Open" })}
          </Button>
          {actions && (
            <Button type="button" size="sm" variant="ghost" className={ghost} disabled={disabled} data-testid="carousel-strip-edit" onClick={() => actions.edit(card)}>
              {formatMessage({ id: "ai_image.edit", defaultMessage: "Edit" })}
            </Button>
          )}
          {actions && card.prompt && card.model && (
            <Button type="button" size="sm" variant="ghost" className={ghost} disabled={disabled} data-testid="carousel-strip-regenerate" onClick={() => actions.regenerate(card)}>
              <RefreshCw className="size-3.5" aria-hidden />
              {formatMessage({ id: "ai_image.regenerate_fill", defaultMessage: "Regenerate…" })}
            </Button>
          )}
          <Button type="button" size="sm" variant="ghost" className={ghost} data-testid="carousel-strip-download" onClick={() => void downloadPhoto(photo, name)}>
            <Download className="size-3.5" aria-hidden />
            {formatMessage({ id: "chat.attach.download", defaultMessage: "Download" })}
          </Button>
          <Button type="button" size="sm" variant="ghost" className={ghost} disabled={addAsElement.busy} data-testid="carousel-strip-add-element" onClick={() => void addAsElement.start({ chatPhotoId: photo.id })}>
            {addAsElement.busy ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <ElementsIcon className="size-3.5" aria-hidden />}
            {formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" })}
          </Button>
        </>
      )}
      {status === "failed" && actions && card.prompt && card.model && card.generation?.errorCode !== "provider_unavailable" && (
        <Button type="button" size="sm" variant="ghost" className={ghost} disabled={disabled} data-testid="carousel-strip-retry" onClick={() => actions.retry(card, undefined, retryPlace)}>
          <RotateCcw className="size-3.5" aria-hidden />
          {formatMessage({ id: "ai_image.retry_fill", defaultMessage: "Try again…" })}
        </Button>
      )}
      {!card.generation && (
        <span className="px-2.5 text-xs text-faint">
          {formatMessage({ id: "chat.carousel.not_drawn", defaultMessage: "Not drawn" })}
        </span>
      )}
      {addAsElement.dialog}
    </span>
  );
}

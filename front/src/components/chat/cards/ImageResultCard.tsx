"use client";

import { useRef, useState } from "react";
import { Clapperboard, Download, Frame, ImageOff, Info, Loader2, Pencil, RefreshCw, Replace, RotateCcw, Trash2 } from "lucide-react";
import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { useTrialImageCap } from "@/components/billing/plans/TrialNote";
import { MdOutlineEditCalendar } from "@/components/ui/reactIconsSubset";
import { useIntl } from "react-intl";

import { ElementEditor } from "@/components/elements/ElementEditor";
import { useAddAsElement } from "@/components/elements/useAddAsElement";
import { ElementsIcon } from "@/components/layout/app-nav";
import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { useCreditReturnPath } from "@/components/billing/CreditReturnScope";
import { AddToPostMenu } from "@/components/chat/attachments/AddToPostMenu";
import { closedPost, placeNumbers, useChatPosts } from "@/components/chat/attachments/ChatPostsContext";
import { ChatPhotoDialog, downloadPhoto } from "@/components/chat/attachments/ChatPhotoDialog";
import { useChatPhotoBackdrop } from "@/components/chat/attachments/useChatPhotoBackdrop";
import { aiImagePriceText } from "@/components/media/aiImageText";
import { ViewerMenuItem } from "@/components/media/MediaViewer";
import { useAiImageModels } from "@/components/media/useAiImageModels";
import { Button } from "@/components/ui/button";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { platformName } from "@/lib/platformNames";
import { toast } from "sonner";
import { studioMutationError } from "@/lib/studioMutationError";
import { reportClientError } from "@/lib/reportClientError";
import { DropdownMenuItem, DropdownMenuSeparator, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger } from "@/components/ui/dropdown-menu";
import type { ActionCard, ChatPhoto } from "@/types/session";

import { type ChatDeleteOptions, DeleteEverywhereDialog } from "./DeleteEverywhereDialog";
import { aspectRatio, ImageDrawing, imageBoxWidth } from "./ImageDrawing";
import { imageCardDetails, imageReferenceNames } from "./imageCardDetails";
import { imageCardPhoto, placedOnOf, type RegenerateModel } from "./imageCardTurns";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { mediaSpecs } from "./mediaSpecs";
import { MEDIA_ART_CLASS, MEDIA_RAIL_BUTTON, MEDIA_RESULT_CLASS, MediaNumber, MediaRail, MediaRailButton, MediaResultMenu, MediaWhere, restoreMediaFocus } from "./MediaResultFrame";
import { imageCardChargedText, imageFillsHint, RegenerateModelPrice } from "@/components/chat/cards/imageCardCharge";
import { cloudLines } from "@/lib/cloudLines";

/** What an image result card's buttons do (none: a read-only view, nothing to press). */
/** A failed carousel slide's Try again: the deck's next slide on the post it goes before, and its own generation. */
export interface SlideRetry {
  beforeMediaId: string | null;
  slideOf: string | null;
}

export interface ImageCardActions {
  /** Edit: this image put in the composer ("What should change?"). */
  edit: (card: ActionCard) => void;
  /** Regenerate: the same request put in the composer, sent as is to redraw — on `model` when another was picked. */
  regenerate: (card: ActionCard, model?: RegenerateModel & { label: string }) => void;
  /** Try again (a failed or refused card): the same request put in the composer; `resolution` another tier of its model. */
  retry: (card: ActionCard, resolution?: string, slide?: SlideRetry) => void;
  /** "Write a post": a plain turn naming its photo. */
  writePost: (card: ActionCard) => void;
  /** "Make a video": the photo as the start of a video, the words to finish in the composer. */
  makeVideo?: (card: ActionCard) => void;
  /** The viewer's Delete; `everywhere`: from Media too (the card's Delete everywhere). */
  deletePhoto?: (photo: ChatPhoto, options?: ChatDeleteOptions) => Promise<void>;
}

interface ImageResultCardProps {
  card: ActionCard;
  /** Posts on the board now: with none, the card offers to write one for the image. */
  postCount: number;
  /** A turn is running: nothing starts now. */
  disabled?: boolean;
  actions?: ImageCardActions;
  /** The latest reply's card: only it still offers Save as character (the reply's question). */
  latest?: boolean;
}

const LINK = "tap-target shrink-0 text-[11px] text-spot-text hover:underline disabled:opacity-50";

/**
 * An image turn's result under its reply: the image (its viewer has
 * Download, Delete and Add to post), its chat number, where it is now — on posts,
 * replaced there by a newer version, or left in the chat and why (by `reason_code`)
 * with Add to post — what it
 * cost, and Edit and Regenerate. While another version of it stands on posts and it does
 * not, "Replace on posts 1, 2, 3" puts it there. A failed one says why and offers Try again; nothing
 * was charged. One its turn could not start (S5b: no generation, the refusal as its
 * `reason_code`) says why instead of drawing: Buy credits, try later, which photo is
 * gone, or Try again.
 */
export function ImageResultCard({ card, postCount, disabled = false, actions, latest = true }: ImageResultCardProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const { openBuyCredits } = useBuyCredits();
  const returnPath = useCreditReturnPath();
  const balance = useOptionalCalendarGate()?.creditBalance ?? null;
  const [viewing, setViewing] = useState<ChatPhoto | null>(null);
  const [loadedRatio, setLoadedRatio] = useState<number | null>(null);
  const [loadedSize, setLoadedSize] = useState<{ width: number; height: number } | null>(null);
  const [replacing, setReplacing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deletingEverywhere, setDeletingEverywhere] = useState(false);
  const resultRef = useRef<HTMLDivElement>(null);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);
  const viewerOpenerRef = useRef<HTMLButtonElement | null>(null);
  const chatPosts = useChatPosts();
  const generation = card.generation ?? null;
  const models = useAiImageModels(!!card.model && generation?.status === "succeeded");
  const details = {
    ...imageCardDetails(card, models),
    charged: imageCardChargedText(card, intl),
  };
  const photo = imageCardPhoto(card);
  const backdrop = useChatPhotoBackdrop();
  // The element its photo is a file of — read on load, or saved to here: Edit element in place of Add.
  const [savedTo, setSavedTo] = useState<{ id: string; name: string } | null>(null);
  const inElement = savedTo ?? card.element ?? null;
  const [editingElement, setEditingElement] = useState<string | null>(null);
  const addAsElement = useAddAsElement("chat_media", (item) => setSavedTo({ id: item.id, name: item.name }));
  const addAsElementLabel = formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" });
  const name = card.photoN
    ? formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: card.photoN })
    : formatMessage({ id: "chat.attach.photo", defaultMessage: "Photo" });

  if (!generation && card.reasonCode && REFUSED.has(card.reasonCode)) {
    return <RefusedImageCard card={card} disabled={disabled} actions={actions} />;
  }

  if (!generation || generation.status === "queued" || generation.status === "running") {
    return (
      <div data-testid="action-image-result" data-status="running" className="flex w-full max-w-[88%] flex-col gap-3 py-1">
        <p className="text-sm text-dim" role="status">
          {card.reasonCode === "stopped"
            ? formatMessage({ id: "chat.image.still_drawing", defaultMessage: "Still drawing — it will appear here" })
            : formatMessage({ id: "chat.tool.draw_image.running", defaultMessage: "Drawing the image..." })}
        </p>
        <ImageDrawing aspect={card.aspect} className="max-w-full" style={{ width: imageBoxWidth(aspectRatio(card.aspect)) }} />
      </div>
    );
  }

  if (generation.status === "failed") {
    // The reply above says why (``image_run.reply_line``); the card only offers Try again (two error lines) —
    // none when our provider account can't pay: a retry fails the same until it is topped up.
    if (!actions || generation.errorCode === "provider_unavailable") return null;
    return (
      <div data-testid="action-image-result" data-status="failed" className="flex w-full max-w-[88%] flex-col gap-1.5 py-1">
        <span>
          {/* The same request into the composer; its price is paid when sent (failed ones charged nothing). */}
          <Hint content={imageFillsHint(card.priceCredits, intl, card.prompt)}>
            <Button type="button" size="sm" variant="outline" disabled={disabled || !card.prompt || !card.model} data-testid="image-result-retry" onClick={() => actions.retry(card)}>
              <RotateCcw className="size-3.5" aria-hidden />
              {formatMessage({ id: "ai_image.retry_fill", defaultMessage: "Try again…" })}
            </Button>
          </Hint>
        </span>
      </div>
    );
  }

  const price = card.priceCredits ?? null;
  const sameModel = models?.models.find((m) => m.id === card.model) ?? null;
  const otherModels = (models?.models ?? []).filter((m) => m.id !== card.model);
  const withPhotos = (card.references ?? []).length > 0;
  const short = typeof balance === "number" && price !== null && price > 0 && balance < price;
  const noPosts = postCount === 0;
  // The one post went out (published, or deleted from its network): the line says so, as its
  // button offers a new draft (AddToPostMenu) — whatever the turn's reason was then.
  const onlyPost = chatPosts?.posts.length === 1 ? chatPosts.posts[0] : null;
  const went = onlyPost ? closedPost(onlyPost) : null;
  // Where the image is now (read on load): on a post — put there by its turn or later —
  // or replaced there by a newer version; else why its turn left it in the chat.
  // Stopped while it drew: the image came after the turn closed. It went nowhere and
  // its chat number comes with the next turn; no warning once it is here.
  // On a thread: which part (`placed.part`, from its parts count).
  const places = placedOnOf(card);
  const on = placeNumbers(places);
  const part = places.length === 1 ? places[0].part ?? null : null;
  // Where another version of it stands and it can take that one's place.
  const replaces = card.replacesOn ?? [];
  const replaceNumbers = placeNumbers(replaces);
  const where = places.length > 0
    ? on.length > 1
      ? formatMessage({ id: "chat.image.on_posts", defaultMessage: "On posts {posts}" }, { posts: on.join(", ") })
      : on.length === 1
      ? part
        ? formatMessage({ id: "chat.image.on_post_part", defaultMessage: "On post {n} ({part, plural, =1 {first part} other {part #}})" }, { n: on[0], part })
        : formatMessage({ id: "chat.image.on_post", defaultMessage: "On post {n}" }, { n: on[0] })
      : formatMessage({ id: "chat.image.on_a_post", defaultMessage: "On a post" })
    : card.replacedOn
      ? card.replacedOn.number
        ? formatMessage({ id: "chat.image.replaced_on_post", defaultMessage: "Replaced on post {n} by a newer version" }, { n: card.replacedOn.number })
        : formatMessage({ id: "chat.image.replaced", defaultMessage: "Replaced by a newer version" })
      : replaceNumbers.length > 0
        ? formatMessage(
          { id: "chat.image.other_version_on", defaultMessage: "In the chat — {count, plural, one {post {posts} has} other {posts {posts} have}} another version" },
          { count: replaceNumbers.length, posts: replaceNumbers.join(", ") },
        )
      : noPosts
        ? null
        : went
          ? formatMessage(
            { id: "chat.image.not_attached_closed", defaultMessage: "Not attached — post 1 {closed, select, deleted {was deleted from {network}} other {is published}}" },
            { closed: went, network: platformName(onlyPost?.contentPlatform, formatMessage({ id: "chat.attach.its_network", defaultMessage: "its network" })) },
          )
          // Left in the chat by choice (no_target) or stopped: the normal state, its Add to post icon says it.
          : card.reasonCode === "stopped" || card.reasonCode === "no_target"
            ? null
            : notAttachedText(card.reasonCode ?? null, formatMessage);

  // The card's shape until the image loads, then the image's own ("Like the photo" resolves on the server).
  const ratio = loadedRatio ?? aspectRatio(card.aspect);
  const downloadLabel = formatMessage({ id: "chat.attach.download", defaultMessage: "Download" });
  const infoLabel = formatMessage({ id: "chat.image.details", defaultMessage: "Image details" });

  return (
    <div ref={resultRef} tabIndex={-1} data-testid="action-image-result" data-status="succeeded" data-chat-media-id={photo?.id} className={MEDIA_RESULT_CLASS} style={{ width: imageBoxWidth(ratio) }}>
      {photo?.url ? (
        // The artwork alone and large; its number and ⋯ on its corners, the actions under it.
        <div className={MEDIA_ART_CLASS} style={{ aspectRatio: String(ratio) }}>
          <button
            type="button"
            onClick={(event) => { viewerOpenerRef.current = event.currentTarget; setViewing(photo); }}
            aria-label={formatMessage({ id: "chat.attach.open", defaultMessage: "Open {photo}" }, { photo: name })}
            className="absolute inset-0 block cursor-zoom-in focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          >
            {/* eslint-disable-next-line @next/next/no-img-element -- a generated chat photo from storage */}
            <img
              src={photo.url}
              alt={name}
              className="size-full object-cover"
              data-testid="image-result-image"
              onLoad={(event) => {
                const { naturalWidth: w, naturalHeight: h } = event.currentTarget;
                if (w > 0 && h > 0) { setLoadedRatio(Math.min(Math.max(w / h, 0.5), 2)); setLoadedSize({ width: w, height: h }); }
              }}
            />
          </button>
          <MediaNumber n={card.photoN} specs={mediaSpecs({ ...loadedSize, resolution: card.resolution, aspect: card.aspect })} testId="image-result-number" />
          <MediaRail>
            {actions && chatPosts && replaceNumbers.length > 0 && (
              <MediaRailButton
                label={chatPosts.busy
                  ? formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
                  : replaceNumbers.length > 4
                    ? formatMessage({ id: "chat.image.replace_on_many", defaultMessage: "Replace on {count} posts" }, { count: replaceNumbers.length })
                    : formatMessage(
                      { id: "chat.image.replace_on", defaultMessage: "Replace on {count, plural, one {post {posts}} other {posts {posts}}}" },
                      { count: replaceNumbers.length, posts: replaceNumbers.join(", ") },
                    )}
                testId="image-result-replace"
                disabled={disabled || chatPosts.busy || replacing}
                onClick={async () => {
                  setReplacing(true);
                  try {
                    await chatPosts.replace(photo);
                  } finally {
                    setReplacing(false);
                  }
                }}
              >
                {replacing ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Replace className="size-4" aria-hidden />}
              </MediaRailButton>
            )}
            {/* A placed image can still go onto another post: the menu marks the ones that have it (one post: Replace is its button). */}
            {actions && !noPosts && !(postCount === 1 && replaceNumbers.length > 0) && (
              <AddToPostMenu photo={photo} placedOn={places.map((place) => place.sessionPostId)} className={MEDIA_RAIL_BUTTON} iconOnly />
            )}
            {actions && places.length === 0 && noPosts && (
              <MediaRailButton label={formatMessage({ id: "chat.image.write_post", defaultMessage: "Write a post" })} testId="image-result-write-post" disabled={disabled} onClick={() => actions.writePost(card)}>
                <MdOutlineEditCalendar className="size-4" aria-hidden />
              </MediaRailButton>
            )}
            {actions?.makeVideo && (
              <MediaRailButton label={formatMessage({ id: "chat.image.make_video", defaultMessage: "Make a video" })} testId="image-result-make-video" disabled={disabled} onClick={() => actions.makeVideo?.(card)}>
                <Clapperboard className="size-4" aria-hidden />
              </MediaRailButton>
            )}
            {actions && (
              <MediaRailButton label={formatMessage({ id: "ai_image.edit", defaultMessage: "Edit" })} testId="image-result-edit" disabled={disabled} onClick={() => actions.edit(card)}>
                <Pencil className="size-4" aria-hidden />
              </MediaRailButton>
            )}
            {backdrop.inChat && (
              <MediaRailButton label={formatMessage({ id: "backdrop.action", defaultMessage: "Put on a background" })} testId="image-result-backdrop" onClick={() => backdrop.start(photo)}>
                <Frame className="size-4" aria-hidden />
              </MediaRailButton>
            )}
            <MediaResultMenu name={name} testId="image-result-more" triggerRef={menuTriggerRef}>
              <DropdownMenuItem data-testid="image-result-info" onSelect={() => { viewerOpenerRef.current = menuTriggerRef.current; setViewing(photo); }}>
                <Info className="size-4" aria-hidden />{infoLabel}
              </DropdownMenuItem>
              <DropdownMenuItem data-testid="image-result-download" onSelect={() => void downloadPhoto(photo, name)}>
                <Download className="size-4" aria-hidden />{downloadLabel}
              </DropdownMenuItem>
              {inElement ? (
                <DropdownMenuItem data-testid="image-result-menu-edit-element" onSelect={() => setEditingElement(inElement.id)}>
                  <ElementsIcon className="size-4" aria-hidden />
                  {formatMessage({ id: "elements.edit_element", defaultMessage: "Edit element" })}
                </DropdownMenuItem>
              ) : (
                <DropdownMenuItem disabled={addAsElement.busy} data-testid="image-result-menu-add-element" onSelect={() => void addAsElement.start({ chatPhotoId: photo.id })}>
                  <ElementsIcon className="size-4" aria-hidden />{addAsElementLabel}
                </DropdownMenuItem>
              )}
              {actions && price !== null && card.prompt && (
                // The same model, named; or another one (a Regenerate after picking Nano Banana redrew on Seedream).
                <DropdownMenuItem disabled={disabled || short} data-testid="image-result-regenerate" onSelect={() => actions.regenerate(card)}>
                  <RefreshCw className="size-4" aria-hidden />
                  {sameModel
                    ? formatMessage({ id: "ai_image.regenerate_with_fill", defaultMessage: "Regenerate with {model}…" }, { model: sameModel.label })
                    : formatMessage({ id: "ai_image.regenerate_fill", defaultMessage: "Regenerate…" })}
                </DropdownMenuItem>
              )}
              {actions && card.prompt && otherModels.length > 0 && (
                <DropdownMenuSub>
                  <DropdownMenuSubTrigger disabled={disabled} data-testid="image-result-regenerate-other">
                    <RefreshCw className="size-4" aria-hidden />
                    {formatMessage({ id: "ai_image.regenerate_other", defaultMessage: "Regenerate with another model" })}
                  </DropdownMenuSubTrigger>
                  <DropdownMenuSubContent>
                    {otherModels.map((model) => (
                      <DropdownMenuItem key={model.id} data-testid="image-result-regenerate-model" data-model={model.id} onSelect={() => actions.regenerate(card, model)}>
                        <span className="flex-1">{model.label}</span>
                        <RegenerateModelPrice model={model} withPhotos={withPhotos} resolution={card.resolution} />
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuSubContent>
                </DropdownMenuSub>
              )}
              {actions?.deletePhoto && (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem variant="destructive" disabled={disabled || deleting} data-testid="image-result-delete" onSelect={() => {
                    resultRef.current?.focus();
                    setDeleting(true);
                    void actions.deletePhoto?.(photo).catch((err) => {
                      toast.error(studioMutationError(err, formatMessage({ id: "chat.attach.delete_failed", defaultMessage: "Couldn't delete the photo. Try again." }), formatMessage));
                      reportClientError("delete chat image", err);
                    }).finally(() => { setDeleting(false); setTimeout(() => resultRef.current?.focus(), 0); });
                  }}>
                    <Trash2 className="size-4" aria-hidden />
                    {formatMessage({ id: "chat.media.delete_from_chat", defaultMessage: "Delete from chat" })}
                  </DropdownMenuItem>
                  <DropdownMenuItem variant="destructive" disabled={disabled || deleting} data-testid="image-result-delete-everywhere" onSelect={() => setDeletingEverywhere(true)}>
                    <Trash2 className="size-4" aria-hidden />
                    {formatMessage({ id: "chat.media.delete_everywhere", defaultMessage: "Delete everywhere" })}
                  </DropdownMenuItem>
                </>
              )}
            </MediaResultMenu>
          </MediaRail>
        </div>
      ) : (
        <span className="flex size-24 shrink-0 flex-col items-center justify-center gap-1 rounded-2xl border border-dashed border-line2 p-1 text-center text-[10.5px] leading-tight text-faint">
          <ImageOff className="size-4" aria-hidden />
          {formatMessage({ id: "chat.attach.expired", defaultMessage: "This file was removed" })}
        </span>
      )}
      <MediaWhere testId="image-result-where">{where}</MediaWhere>
      {latest && actions && (card.saveAs === "character" || card.saveAs === "location") && photo && !inElement && (
        // The reply asks "Save it as a character…?": its yes opens Add as element with the sheet and its category
        // chosen, to name it (12-11: "…").
        <Button type="button" size="sm" variant="outline" className="self-start" disabled={disabled || addAsElement.busy} data-testid="image-result-save-character"
          onClick={() => void addAsElement.start({ chatPhotoId: photo.id, category: card.saveAs })}>
          <ElementsIcon className="size-3.5" aria-hidden />
          {card.saveAs === "location"
            ? formatMessage({ id: "chat.image.save_location", defaultMessage: "Save as location" })
            : formatMessage({ id: "chat.image.save_character", defaultMessage: "Save as character" })}
        </Button>
      )}
      {actions && short && (
        <button
          type="button"
          data-testid="image-result-buy-credits"
          onClick={() => openBuyCredits({ neededCredits: Math.ceil((price ?? 0) - (balance as number)), returnPath })}
          className={cn(LINK, "self-start")}
        >
          <NextStepLabel />
        </button>
      )}
      {actions?.deletePhoto && photo && (
        <DeleteEverywhereDialog
          open={deletingEverywhere}
          onOpenChange={setDeletingEverywhere}
          kind="image"
          ids={[photo.id]}
          onDelete={(options) => actions.deletePhoto?.(photo, options) ?? Promise.resolve()}
        />
      )}
      <ChatPhotoDialog
        photo={viewing}
        onOpenChange={(next) => { if (!next) setViewing(null); }}
        onCloseAutoFocus={(event) => restoreMediaFocus(event, viewerOpenerRef.current, resultRef.current)}
        onDelete={actions?.deletePhoto}
        deleteBlocked={disabled}
        inLibrary
        generated={details}
        // Its card's own actions, in the same words (the viewer and the card match).
        extra={actions && (
          <>
            <ViewerMenuItem testId="image-viewer-edit" icon={<Pencil aria-hidden />} disabled={disabled}
              onSelect={() => { setViewing(null); actions.edit(card); }}
              label={formatMessage({ id: "ai_image.edit", defaultMessage: "Edit" })} />
            {actions.makeVideo && (
              <ViewerMenuItem testId="image-viewer-make-video" icon={<Clapperboard aria-hidden />} disabled={disabled}
                onSelect={() => { setViewing(null); actions.makeVideo?.(card); }}
                label={formatMessage({ id: "chat.image.make_video", defaultMessage: "Make a video" })} />
            )}
          </>
        )}
      />
      {addAsElement.dialog}
      {backdrop.dialog}
      {editingElement && <ElementEditor id={editingElement} onClose={() => setEditingElement(null)} />}
    </div>
  );
}

/** Why the image stayed in the chat, by its code. */
function notAttachedText(code: ActionCard["reasonCode"], formatMessage: ReturnType<typeof useIntl>["formatMessage"]): string {
  switch (code) {
    case "post_full":
      return formatMessage({ id: "chat.image.not_attached_full", defaultMessage: "Not attached — the post has no room for more media" });
    case "media_mix":
      return formatMessage({ id: "chat.image.not_attached_mix", defaultMessage: "Not attached — the post has a video or GIF that must go alone" });
    case "post_unavailable":
      return formatMessage({ id: "chat.image.not_attached_busy", defaultMessage: "Not attached — the post couldn't take it right now" });
    case "post_gone":
      return formatMessage({ id: "chat.image.not_attached_gone", defaultMessage: "Not attached — the post was deleted or archived" });
    default:
      // Its turn put it on a post; it is on none now (taken off, or the post left the board).
      return formatMessage({ id: "chat.image.not_on_post", defaultMessage: "No longer on a post" });
  }
}

/** The codes of an image its turn asked for and could not start: no generation, nothing charged. */
const REFUSED = new Set<NonNullable<ActionCard["reasonCode"]>>(["credit_limit", "trial_limit", "rate_limited", "reference_unavailable", "not_started", "post_full"]);

/** An image that was never drawn: why (by its code) and what can be done. */
function RefusedImageCard({ card, disabled, actions }: { card: ActionCard; disabled: boolean; actions?: ImageCardActions }) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const { openBuyCredits, openStartNow } = useBuyCredits();
  const returnPath = useCreditReturnPath();
  const balance = useOptionalCalendarGate()?.creditBalance ?? null;
  const price = card.priceCredits ?? null;
  const onTrial = card.reasonCode === "trial_limit";
  const trialCap = useTrialImageCap(onTrial);
  const short = card.reasonCode === "credit_limit" && (price !== 0 && (typeof balance !== "number" || price === null || balance < price));
  // A carousel refused whole before any slide: its line names the slides.
  const deck = card.slide == null && card.slides ? card.slides : null;
  let line: string;
  switch (card.reasonCode) {
    case "credit_limit":
      line = price === 0
        ? formatMessage({ id: "chat.image.refused_free", defaultMessage: "This image wasn't started. It is free on your subscription; try again." })
        : deck && price !== null
        ? formatMessage(
          { id: "chat.image.refused_credits_deck", defaultMessage: "Not drawn — the {count} slides need {price} and there aren't enough credits." },
          { count: deck, price: aiImagePriceText(price, intl) },
        )
        : price !== null
        ? formatMessage(
          { id: "chat.image.refused_credits", defaultMessage: "Not drawn — it needs {price} and there aren't enough credits." },
          { price: aiImagePriceText(price, intl) },
        )
        : formatMessage({ id: "chat.image.refused_credits_plain", defaultMessage: "Not drawn — there aren't enough credits." });
      break;
    case "trial_limit":
      line = (!deck && price !== null && trialCap !== null && price > trialCap
        ? cloudLines.imageTrialPrice?.(formatMessage, trialCap)
        : cloudLines.imageTrialLimit?.(formatMessage))
        ?? formatMessage({ id: "chat.image.refused_other", defaultMessage: "Not drawn — the image couldn't be started." });
      break;
    case "rate_limited":
      line = deck
        ? formatMessage(
          { id: "chat.image.refused_rate_deck", defaultMessage: "Not drawn — {count} slides would pass the images one hour allows.{time, select, none {} other { Try again after {time}.}}" },
          { count: deck, time: card.retryAt ? intl.formatTime(new Date(card.retryAt), { hour: "numeric", minute: "2-digit" }) : "none" },
        )
        : card.retryAt
        ? formatMessage(
          { id: "chat.image.refused_rate_at", defaultMessage: "Not drawn — that's as many images as one hour allows. Try again after {time}." },
          { time: intl.formatTime(new Date(card.retryAt), { hour: "numeric", minute: "2-digit" }) },
        )
        : formatMessage({ id: "chat.image.refused_rate", defaultMessage: "Not drawn — that's as many images as one hour allows. Try again later." });
      break;
    case "post_full":
      line = formatMessage({ id: "chat.image.refused_full", defaultMessage: "Not drawn — the post has no room for another image." });
      break;
    case "reference_unavailable":
      line = formatMessage(
        { id: "chat.image.refused_photo", defaultMessage: "Not drawn — {photos, select, none {a photo it starts from} other {{photos}}} can't be used any more (deleted or expired)." },
        { photos: imageReferenceNames(card.references ?? [], intl) ?? "none" },
      );
      break;
    default:
      line = formatMessage({ id: "chat.image.refused_other", defaultMessage: "Not drawn — the image couldn't be started." });
  }
  // Try again where it may work now: not while the hour's limit or a gone photo still refuses it, not short of credits.
  // A deck's card holds its cover's prompt alone: asking again is a new carousel message, not this request.
  const canRetry = !deck && !!actions && !!card.prompt && !!card.model
    && (card.reasonCode === "not_started" || (card.reasonCode === "credit_limit" && !short));
  // Short of credits with a cheaper tier the balance covers: that tier's request into the composer.
  const cheaper = !deck && card.reasonCode === "credit_limit" && short && !!actions && !!card.prompt && !!card.model
    && !!card.affordableResolution && typeof card.affordablePriceCredits === "number" ? card.affordableResolution : null;
  return (
    <div data-testid="action-image-result" data-status="refused" data-reason={card.reasonCode ?? undefined} className="flex w-full max-w-[88%] flex-col gap-1.5 py-1">
      <p className="flex items-start gap-2 text-sm text-dim" data-testid="image-result-refused">
        <ImageOff className="mt-0.5 size-3.5 shrink-0" aria-hidden />
        <span>{line}</span>
      </p>
      {actions && (short || onTrial || canRetry || cheaper) && (
        <span className="flex flex-wrap items-center gap-2">
          {onTrial && (
            <Button type="button" size="sm" variant="accent" data-testid="image-result-start-plan" onClick={() => openStartNow("limit")}>
              <NextStepLabel trialLimit />
            </Button>
          )}
          {short && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="image-result-buy-credits"
              onClick={() => openBuyCredits({ neededCredits: Math.max(1, Math.ceil((price ?? 0) - (typeof balance === "number" ? balance : 0))), returnPath })}
            >
              <NextStepLabel />
            </Button>
          )}
          {cheaper && (
            <Hint content={imageFillsHint(card.affordablePriceCredits, intl, card.prompt)}>
              <Button type="button" size="sm" variant="outline" disabled={disabled} data-testid="image-result-retry-cheaper" onClick={() => actions.retry(card, cheaper)}>
                <RotateCcw className="size-3.5" aria-hidden />
                {formatMessage(
                  { id: "chat.image.try_cheaper", defaultMessage: "Try at {resolution}" },
                  { resolution: cheaper, price: aiImagePriceText(card.affordablePriceCredits as number, intl) },
                )}
              </Button>
            </Hint>
          )}
          {canRetry && (
            <Hint content={imageFillsHint(price, intl, card.prompt)}>
              <Button type="button" size="sm" variant="outline" disabled={disabled} data-testid="image-result-retry" onClick={() => actions.retry(card)}>
                <RotateCcw className="size-3.5" aria-hidden />
                {formatMessage({ id: "ai_image.retry_fill", defaultMessage: "Try again…" })}
              </Button>
            </Hint>
          )}
        </span>
      )}
    </div>
  );
}

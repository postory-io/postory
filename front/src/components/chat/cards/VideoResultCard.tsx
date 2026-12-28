"use client";

import { usePlanGate } from "@/components/billing/plans/usePlanGate";
import { VideoPlayer } from "@/components/ui/video-player";
import { Brush, Clapperboard, Download, FastForward, Film, ImagePlus, Info, Maximize2, Pencil, RefreshCw, Trash2, VideoOff } from "lucide-react";
import { MdOutlineEditCalendar, RiHdLine } from "@/components/ui/reactIconsSubset";
import { useRef, useState } from "react";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import { AddToPostMenu } from "@/components/chat/attachments/AddToPostMenu";
import { useAddAsElement } from "@/components/elements/useAddAsElement";
import { ElementsIcon } from "@/components/layout/app-nav";
import { placeNumbers, useChatPosts } from "@/components/chat/attachments/ChatPostsContext";
import { downloadPhoto } from "@/components/chat/attachments/ChatPhotoDialog";
import { videoMakeWithLabel } from "@/components/chat/cards/videoCardPrice";
import { aiVideoFailureText, aiVideoPlaceText, canUpscale, isVideoChange, isVideoEdit, isVideoUpscale, peopleVideoModel } from "@/components/media/aiVideoText";
import { UpscaleVideoDialog } from "@/components/media/UpscaleVideoDialog";
import { aiVideoPrice, referenceSeconds, choiceFor } from "@/components/media/useAiVideoForm";
import { useAiVideoGeneration } from "@/components/media/useAiVideoGeneration";
import { Button } from "@/components/ui/button";
import { studioMutationError } from "@/lib/studioMutationError";
import { cn } from "@/lib/utils";
import { reportClientError } from "@/lib/reportClientError";
import { DropdownMenuItem, DropdownMenuSeparator } from "@/components/ui/dropdown-menu";
import { MEDIA_ART_CLASS, MEDIA_RAIL_BUTTON, MEDIA_RESULT_CLASS, MediaNumber, MediaRail, MediaRailButton, MediaResultMenu, MediaWhere, restoreMediaFocus } from "./MediaResultFrame";
import type { ActionCard, ChatVideoCard } from "@/types/session";

import { aspectRatio } from "./ImageDrawing";
import { videoMakingProps, VideoProgress, videoName, videoPhoto, type VideoCardActions } from "./videoCardParts";
import { cardLimits, showNewest, UPSCALE_LINE, useVideoCardRun, videoRunning } from "./videoCardRun";
import { changeVideoFill, realPersonFill, regenerateVideoFill, videoWritePostFill } from "./videoCardFills";
import { DeleteEverywhereDialog } from "./DeleteEverywhereDialog";
import { newTakeOf, VideoNewTake } from "./VideoNewTake";
import { VideoViewerDialog } from "./VideoViewerDialog";
import { mediaSpecs } from "./mediaSpecs";
import { VIDEO_STAGE_CLASS, videoStageStyle } from "./videoCardSize";

interface VideoResultCardProps {
  card: ActionCard;
  /** A turn is running: nothing starts now. */
  disabled?: boolean;
  /** What the card can do; none: a read-only view. */
  actions?: VideoCardActions;
}

/** A generated clip: native player first, identity and every action in its grouped footer. */
export function VideoResultCard({ card, disabled = false, actions }: VideoResultCardProps) {
  const intl = useIntl();
  const { openUpgrade } = usePlanGate();
  const { formatMessage } = intl;
  const video = card.video;
  const { catalogue } = useAiVideoGeneration(true);
  const { generation, startedAt, run, start } = useVideoCardRun(video?.generation ?? null, actions?.reload);
  const [deleting, setDeleting] = useState(false);
  const [painted, setPainted] = useState(false);
  const [viewing, setViewing] = useState(false);
  const [deletingEverywhere, setDeletingEverywhere] = useState(false);
  const [upscaling, setUpscaling] = useState(false);
  // Recreate in 1080p's run: its card goes to the chat's end (the server writes it, the reload shows it, scrolled
  // to); this one only keeps the button busy until it settles.
  const upscale = useVideoCardRun(null, actions?.reload);
  const player = useRef<HTMLVideoElement>(null);
  const resultRef = useRef<HTMLDivElement>(null);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);
  const addAsElement = useAddAsElement("chat_media");
  const boardPosts = useChatPosts()?.posts.length ?? 0;
  const replaceMediaId = video?.target === "post" ? video.placedOn[0]?.mediaId ?? null : null;
  if (!video) return null;
  const name = videoName(video, intl);

  if (videoRunning(generation) && generation) {
    return (
      <div data-testid="action-video-result" data-status="running" className="my-3 flex w-full max-w-full flex-col gap-2">
        <VideoProgress status={generation.status} startedAt={startedAt} testId="video-result-running" photoUrl={video.startFrame?.url} {...videoMakingProps(video, generation, catalogue)} />
      </div>
    );
  }

  if (generation?.status === "failed" || run.kind === "refused") {
    const code = run.kind === "refused" ? run.code : generation?.errorCode ?? "internal_error";
    // The model refused a real person: the model that takes one and everything the clip carries, or the person drawn first from words on Seedream, put in the composer.
    const people = code === "real_person_refused" ? peopleVideoModel(catalogue, { photos: video.referencePhotos?.length, videos: video.referenceVideos?.length, audios: video.referenceAudios?.length }) : null;
    const personFill = code === "real_person_refused" && actions?.compose ? realPersonFill(video, intl) : null;
    const choice = people ? choiceFor(people, { aspect: video.aspect, duration: video.durationS, resolution: video.resolution, sound: video.sound }) : null;
    const price = people && choice ? aiVideoPrice(people, choice, !!video.startFrame, referenceSeconds(video.referenceVideos ?? [])) : null;
    return (
      <div data-testid="action-video-result" data-status="failed" className="flex w-full max-w-[88%] flex-col gap-1.5 py-1">
        <p className="flex items-start gap-2 text-sm text-dim" data-testid="video-result-failed">
          <VideoOff className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          <span>{aiVideoFailureText(code, intl, { model: generation?.model ?? video.model, catalogue, ...cardLimits(run, generation) })}</span>
        </p>
        {actions && ((people && choice && price !== null) || personFill) && (
          <span className="flex flex-wrap items-center gap-2">
            {personFill && (
              <Button type="button" size="sm" variant="outline" disabled={disabled} data-testid="video-result-draw-person" onClick={() => actions.compose?.(personFill)}>
                <ImagePlus className="size-3.5" aria-hidden />
                {formatMessage({ id: "ai_video.choice.draw_person", defaultMessage: "Create the character from words" })}
              </Button>
            )}
            {people && choice && price !== null && <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={disabled}
              data-testid="video-result-people"
              onClick={() => void start({
                video, sessionId: actions.sessionId, replaceMediaId,
                override: {
                  model: people.id, aspect: choice.aspect, durationS: choice.duration, resolution: choice.resolution, sound: choice.sound,
                  endFrame: people.frames.includes("last_frame") ? video.endFrame : null,
                },
              })}
            >
              <Clapperboard className="size-3.5" aria-hidden />
              {videoMakeWithLabel(people.label, price, intl)}
            </Button>}
          </span>
        )}
      </div>
    );
  }

  const photo = videoPhoto(video);
  const ratio = video.width && video.height ? Math.min(Math.max(video.width / video.height, 0.5), 2) : aspectRatio(video.aspect);
  // Where it is, the one line under it (as the image card's): on which posts — unless the one
  // post's button says it ("On post 1") — or, made for a post and left in the chat, why.
  const posts = placeNumbers(video.placedOn);
  const where = posts.length > 0
    ? (actions && boardPosts === 1 ? null : formatMessage(
      { id: "ai_video.chat.on_posts", defaultMessage: "On {count, plural, one {post {posts}} other {posts {posts}}}" },
      { count: posts.length, posts: posts.join(", ") },
    ))
    : video.target === "post" && video.placed === false
      ? aiVideoPlaceText(video.placeReason, intl)
      : null;
  // The viewer plays it large: the card's own player stops, never two at once.
  const openViewer = () => {
    player.current?.pause();
    setViewing(true);
  };
  const detailsLabel = formatMessage({ id: "ai_video.chat.details", defaultMessage: "Video details" });
  // An edit of the user's own clips, a 1080p copy or a changed clip has no model and no prompt to set again: no Edit.
  const edit = actions?.edit && !isVideoEdit(video.model) && !isVideoUpscale(video.model, catalogue) && !isVideoChange(video.model, catalogue)
    ? () => actions.edit?.(video) : undefined;
  const take = edit && photo && actions?.editing === photo.id ? newTakeOf(video, catalogue, intl) : null;
  const downloadLabel = formatMessage({ id: "ai_video.chat.download", defaultMessage: "Download" });
  // Below 1080p: Recreate in 1080p — a new video in this chat, this one kept.
  const upscaleLabel = formatMessage({ id: "ai_video.upscale.title", defaultMessage: "Recreate in 1080p" });
  const upscaleRunning = videoRunning(upscale.generation);
  const offersUpscale = !!actions && !!photo && !!video.url && canUpscale(video.width, video.height, video.model, catalogue);
  // Any made clip: Change video — the clip into the composer with a changer picked, the words typed
  // there; the change is a new video in this chat, this one kept.
  const changeLabel = formatMessage({ id: "ai_video.change.title", defaultMessage: "Change video" });
  const offersChange = !!actions?.compose && !!photo && !!video.url;
  const addAsElementLabel = formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" });
  // Continue video: the next part of one video, asked in the composer — the agent carries it on from its
  // end on the same model; a clip no model made (an edit, a 1080p copy, a change) has none to carry it on.
  const continueLabel = formatMessage({ id: "ai_video.continue.action", defaultMessage: "Continue video" });
  const nextStep = actions?.compose && video.url ? seriesNextStep(video, intl) : null;
  const offersContinue = !!actions?.compose && !!video.videoN && !!video.url && !isVideoEdit(video.model) && !isVideoUpscale(video.model, catalogue) && !isVideoChange(video.model, catalogue);

  return (
    <div ref={resultRef} tabIndex={-1} data-testid="action-video-result" data-status={video.url ? "made" : "removed"} data-chat-media-id={photo?.id} className={cn(MEDIA_RESULT_CLASS, "w-full")}>
      {video.url && photo ? (
        // The clip alone and large; its number and ⋯ on its top corners, clear of the player's controls.
        // The stage: the full width of the column, the clip's shape inside it; a clip too tall for it stands in the middle,
        // a blurred copy of its poster on both sides.
        <div className={cn(MEDIA_ART_CLASS, VIDEO_STAGE_CLASS, painted ? "bg-black" : "bg-panel")} style={videoStageStyle(ratio)} data-testid="video-result-stage">
          {video.posterUrl ? (
            // eslint-disable-next-line @next/next/no-img-element -- the clip's own poster, blurred behind it
            <img src={video.posterUrl} alt="" aria-hidden className="pointer-events-none absolute inset-0 size-full scale-125 object-cover opacity-50 blur-2xl" />
          ) : null}
          {/* Until its first frame paints, the film placeholder (as Media's tiles) shows through the still-empty player, never a black box. */}
          {!painted && (
            <span aria-hidden className="pointer-events-none absolute inset-0 flex items-center justify-center text-faint">
              <Film className="size-6" />
            </span>
          )}
          <VideoPlayer
            ref={player}
            wrapperClassName="size-full"
            onLoadedData={() => setPainted(true)}
            // No poster yet: the media fragment makes the browser paint the clip's first frame, never a black box.
            src={video.posterUrl ? video.url : `${video.url}#t=0.1`}
            poster={video.posterUrl ?? undefined}
            controls
            // One ⋯ on the clip, ours (its Download is there): the browser's own menu off (fresh).
            controlsList="nodownload noplaybackrate noremoteplayback"
            disablePictureInPicture
            playsInline
            preload="metadata"
            aria-label={name}
            className="relative size-full object-contain"
            data-testid="video-result-player"
          />
          <MediaNumber n={video.videoN} video specs={mediaSpecs({ width: video.width, height: video.height, video: true, resolution: video.resolution, aspect: video.aspect })} testId="video-result-number" />
          <MediaRail>
            {actions && (boardPosts === 0 && video.placedOn.length === 0 && actions.compose ? (
              // No post in the chat yet: Write a post, as the image's, never a disabled Add to post.
              <MediaRailButton label={formatMessage({ id: "chat.image.write_post", defaultMessage: "Write a post" })} testId="video-result-write-post" disabled={disabled} onClick={() => actions.compose?.(videoWritePostFill(video, photo, intl))}>
                <MdOutlineEditCalendar className="size-4" aria-hidden />
              </MediaRailButton>
            ) : (
              <AddToPostMenu photo={photo} placedOn={video.placedOn.map((place) => place.sessionPostId)} className={MEDIA_RAIL_BUTTON} iconOnly />
            ))}
            {edit && (
              <MediaRailButton label={formatMessage({ id: "ai_video.chat.edit", defaultMessage: "Edit" })} testId="video-result-edit" disabled={disabled} onClick={edit}>
                <Pencil className="size-4" aria-hidden />
              </MediaRailButton>
            )}
            {/* The clip large, with everything it can do (the card keeps only the main icons; Save frame,
                Recreate in 1080p, Change and Add as element are in the viewer and under ⋯). */}
            <MediaRailButton label={formatMessage({ id: "chat.media.open_viewer", defaultMessage: "Open" })} testId="video-result-open" onClick={openViewer}>
              <Maximize2 className="size-4" aria-hidden />
            </MediaRailButton>
            <MediaResultMenu name={name} testId="video-result-more" triggerRef={menuTriggerRef}>
              <DropdownMenuItem data-testid="video-result-info" onSelect={openViewer}>
                <Info className="size-4" aria-hidden />{detailsLabel}
              </DropdownMenuItem>
              {offersUpscale && (
                <DropdownMenuItem disabled={disabled || upscaleRunning} data-testid="video-result-menu-upscale" onSelect={() => { if (!openUpgrade("video_editing")) setUpscaling(true) }}>
                  <RiHdLine className="size-4" aria-hidden />{upscaleLabel}
                </DropdownMenuItem>
              )}
              {offersChange && (
                <DropdownMenuItem disabled={disabled} data-testid="video-result-menu-change" onSelect={() => { if (!openUpgrade("video_editing")) actions?.compose?.(changeVideoFill(photo, video.durationSeconds)); }}>
                  <Brush className="size-4" aria-hidden />{changeLabel}
                </DropdownMenuItem>
              )}
              {offersContinue && (
                // Regenerate: a new take — the ask typed in the composer, their notes after it.
                <DropdownMenuItem
                  disabled={disabled} data-testid="video-result-menu-regenerate"
                  onSelect={() => actions?.compose?.(regenerateVideoFill(video, catalogue, intl))}
                >
                  <RefreshCw className="size-4" aria-hidden />{formatMessage({ id: "ai_video.regenerate.action", defaultMessage: "Regenerate" })}
                </DropdownMenuItem>
              )}
              {offersContinue && (
                <DropdownMenuItem
                  disabled={disabled} data-testid="video-result-menu-continue"
                  onSelect={() => actions?.compose?.({ text: formatMessage({ id: "chat.video.continue_turn", defaultMessage: "Continue Video {n}: " }, { n: video.videoN }), videoOn: true })}
                >
                  <FastForward className="size-4" aria-hidden />{continueLabel}
                </DropdownMenuItem>
              )}
              <DropdownMenuItem data-testid="video-result-download" onSelect={() => void downloadPhoto(photo, name)}>
                <Download className="size-4" aria-hidden />{downloadLabel}
              </DropdownMenuItem>
              <DropdownMenuItem disabled={addAsElement.busy} data-testid="video-result-menu-add-element" onSelect={() => void addAsElement.start({ chatPhotoId: photo.id })}>
                <ElementsIcon className="size-4" aria-hidden />{addAsElementLabel}
              </DropdownMenuItem>
              {actions?.deleteVideo && (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    variant="destructive"
                    disabled={disabled || deleting}
                    data-testid="video-result-delete"
                    onSelect={() => {
                      resultRef.current?.focus();
                      setDeleting(true);
                      void actions.deleteVideo?.(photo).catch((err) => {
                        toast.error(studioMutationError(err, formatMessage({ id: "ai_video.chat.delete_failed", defaultMessage: "Couldn't delete the video. Try again." }), formatMessage));
                        reportClientError("delete chat video", err);
                      }).finally(() => { setDeleting(false); setTimeout(() => resultRef.current?.focus(), 0); });
                    }}
                  >
                    <Trash2 className="size-4" aria-hidden />
                    {formatMessage({ id: "chat.media.delete_from_chat", defaultMessage: "Delete from chat" })}
                  </DropdownMenuItem>
                  <DropdownMenuItem variant="destructive" disabled={disabled || deleting} data-testid="video-result-delete-everywhere" onSelect={() => setDeletingEverywhere(true)}>
                    <Trash2 className="size-4" aria-hidden />
                    {formatMessage({ id: "chat.media.delete_everywhere", defaultMessage: "Delete everywhere" })}
                  </DropdownMenuItem>
                </>
              )}
            </MediaResultMenu>
          </MediaRail>
        </div>
      ) : (
        <span className="flex size-24 shrink-0 flex-col items-center justify-center gap-1 rounded-2xl border border-dashed border-line2 p-1 text-center text-[10.5px] leading-tight text-faint" data-testid="video-result-removed">
          <VideoOff className="size-4" aria-hidden />
          {formatMessage({ id: "ai_video.chat.removed", defaultMessage: "This video was deleted" })}
        </span>
      )}
      <MediaWhere testId="video-result-where">{where}</MediaWhere>
      {take && actions && (
        <VideoNewTake
          key={photo?.id} made={video} take={take} catalogue={catalogue} disabled={disabled}
          actions={{ ...actions, closeEdit: () => { actions.closeEdit?.(); setTimeout(() => resultRef.current?.focus({ preventScroll: true }), 0); } }}
        />
      )}
      {nextStep && (
        // A part of a video in parts: the next part, or the join after the last, asked in
        // the composer — the agent makes it with the same hero, place and voice.
        <span className="flex flex-wrap items-center gap-2">
          <Button type="button" size="sm" variant="outline" disabled={disabled} data-testid="video-result-next-part" onClick={() => actions?.compose?.({ text: nextStep.text })}>
            <FastForward className="size-3.5" aria-hidden />
            {nextStep.label}
          </Button>
        </span>
      )}
      {offersUpscale && photo && actions && (
        <UpscaleVideoDialog
          open={upscaling}
          onOpenChange={setUpscaling}
          video={{ kind: "chat_video", id: photo.id }}
          previewUrl={video.url}
          sessionId={actions.sessionId}
          onStarted={(made) => {
            upscale.adopt(made);
            actions.reload();
            showNewest(UPSCALE_LINE);
          }}
        />
      )}
      {actions?.deleteVideo && photo && (
        <DeleteEverywhereDialog
          open={deletingEverywhere}
          onOpenChange={setDeletingEverywhere}
          kind="video"
          ids={[photo.id]}
          onDelete={(options) => actions.deleteVideo?.(photo, options) ?? Promise.resolve()}
        />
      )}
      {photo && (
        <VideoViewerDialog
          video={video}
          name={name}
          open={viewing}
          onOpenChange={setViewing}
          onCloseAutoFocus={(event) => restoreMediaFocus(event, menuTriggerRef.current, resultRef.current)}
          catalogue={catalogue}
          actions={actions}
          onEdit={edit}
          disabled={disabled}
        />
      )}
      {addAsElement.dialog}
    </div>
  );
}

/** A made part's next step: the next part's ask, or the join's once it is the last; none off a series. */
export function seriesNextStep(video: ChatVideoCard, intl: IntlShape): { label: string; text: string } | null {
  const series = video.series;
  if (!series || series.part < 1 || series.part > series.of || series.of < 2) return null;
  const title = series.title || intl.formatMessage({ id: "ai_video.series.untitled", defaultMessage: "the video" });
  if (series.part < series.of) {
    const next = series.part + 1;
    return {
      label: intl.formatMessage({ id: "ai_video.series.next_part", defaultMessage: "Make part {n}" }, { n: next }),
      text: intl.formatMessage({ id: "ai_video.series.next_part_turn", defaultMessage: "Make part {n} of \u201c{title}\u201d." }, { n: next, title }),
    };
  }
  return {
    label: intl.formatMessage({ id: "ai_video.series.join", defaultMessage: "Join the parts" }),
    text: intl.formatMessage({ id: "ai_video.series.join_turn", defaultMessage: "Join the {n} parts of \u201c{title}\u201d." }, { n: series.of, title }),
  };
}

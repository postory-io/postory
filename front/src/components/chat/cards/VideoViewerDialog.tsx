"use client";

import { usePlanGate } from "@/components/billing/plans/usePlanGate";
import { Brush, Clapperboard, Download, FastForward, Loader2, Pencil, RefreshCw } from "lucide-react";
import { createElement, useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { AddToPostMenu } from "@/components/chat/attachments/AddToPostMenu";
import { downloadPhoto, useHoldsViewer } from "@/components/chat/attachments/ChatPhotoDialog";
import { aiVideoAspectLabel, canUpscale, isVideoChange, isVideoEdit, isVideoUpscale, videoEditLabel, videoEditSources, videoMakerOf, videoModelLabel } from "@/components/media/aiVideoText";
import { MediaAiInputs } from "@/components/media/MediaAiInputs";
import { MediaViewerDialog, ViewerDeleteTool, ViewerMenuItem, ViewerTool } from "@/components/media/MediaViewer";
import { UpscaleVideoDialog } from "@/components/media/UpscaleVideoDialog";
import { ViewerFacts, ViewerPrompt, ViewerRow } from "@/components/media/viewerParts";
import { useAddAsElement } from "@/components/elements/useAddAsElement";
import { ElementsIcon } from "@/components/layout/app-nav";
import { RiHdLine } from "@/components/ui/reactIconsSubset";
import type { MediaAiInput } from "@/components/media/mediaAiEdit";
import { studioMutationError } from "@/lib/studioMutationError";
import { getAiVideoGeneration, type AiVideoGeneration, type AiVideoModels } from "@/services/aiVideos";
import { getLibraryAsset } from "@/services/mediaLibrary";
import type { ChatVideoCard } from "@/types/session";
import { getVideoMakerIcon } from "@/utils/referenceIcons";

import { DeleteEverywhereDialog } from "./DeleteEverywhereDialog";
import { SaveFrameMenu } from "./SaveFrameMenu";
import { VideoFrames, videoPhoto, type VideoCardActions } from "./videoCardParts";
import { showNewest, UPSCALE_LINE } from "./videoCardRun";
import { changeVideoFill, regenerateVideoFill } from "./videoCardFills";
import { VideoChargedRow } from "@/components/chat/cards/chatCardCharge";

interface VideoViewerDialogProps {
  video: ChatVideoCard;
  /** "Video 3": the title. */
  name: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Restore to a persistent opener when opened from a transient menu item. */
  onCloseAutoFocus?: (event: Event) => void;
  catalogue: AiVideoModels | null;
  /** What it can do; none: a read-only view (only Download). */
  actions?: VideoCardActions;
  /** Edit: its card opened again in the chat (the viewer closes first). */
  onEdit?: () => void;
  /** A turn is running: Edit and Delete wait. */
  disabled?: boolean;
}

/** "1080p (1080×1920)": the named resolution and the pixel size when known. */
function sizeText(resolution: string, width?: number | null, height?: number | null): string {
  return width && height ? `${resolution} (${width}×${height})` : resolution;
}

/**
 * A made AI video in the one media viewer: the clip as large as the screen allows,
 * playing; in the panel the prompts, the model with its logo, length, shape, resolution, sound, the frames and
 * reference clips it started from, the skills applied and what it cost; Add to post the one button, and in its ⋯
 * Edit, Change, Continue, Recreate in 1080p, Save frame and Add as element — the actions its card has; Download and
 * Delete on top. The one viewer every place that opens a made chat video uses.
 */
export function VideoViewerDialog({ video, name, open, onOpenChange, onCloseAutoFocus, catalogue, actions, onEdit, disabled = false }: VideoViewerDialogProps) {
  const intl = useIntl();
  const { openUpgrade } = usePlanGate();
  const { formatMessage } = intl;
  useHoldsViewer(open);
  const generationId = video.generation?.id ?? null;
  const [detail, setDetail] = useState<AiVideoGeneration | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deletingEverywhere, setDeletingEverywhere] = useState(false);
  const [upscaling, setUpscaling] = useState(false);
  const addAsElement = useAddAsElement("chat_media");
  const editingOnClose = useRef(false);
  const playerRef = useRef<HTMLVideoElement>(null);
  // The skills and the exact prompt sent are the generation's own: read when the viewer opens.
  useEffect(() => {
    if (!open || !generationId) return;
    let live = true;
    getAiVideoGeneration(generationId).then((g) => { if (live) setDetail(g); }).catch(() => undefined);
    return () => { live = false; };
  }, [open, generationId]);
  // The reference clips, each as a thumb (a deleted one "Gone"): its library file's inputs.
  const madeAssetId = detail?.video?.asset_id ?? detail?.asset_id ?? null;
  const [referenceInputs, setReferenceInputs] = useState<MediaAiInput[] | null>(null);
  useEffect(() => {
    if (!open || !madeAssetId || !(detail?.reference_videos?.length)) return;
    let live = true;
    getLibraryAsset(madeAssetId)
      .then((asset) => { if (live) setReferenceInputs((asset.ai?.inputs ?? []).filter((input) => input.role === "reference")); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [open, madeAssetId, detail?.reference_videos?.length]);

  const photo = videoPhoto(video);
  const model = catalogue?.models.find((m) => m.id === video.model) ?? null;
  // An edit of the user's own clips (`videos.edit`): no model; what it was made from instead.
  const edited = isVideoEdit(video.model);
  // Recreated in 1080p: the upscaler is its model; the clip it came from, before → now, instead of references.
  const upscaled = isVideoUpscale(video.model, catalogue);
  // Changed: the changer is its model, the words what it changed; the clip it came from, not references.
  const changed = isVideoChange(video.model, catalogue);
  const source = upscaled || changed ? video.referenceVideos[0] ?? null : null;
  const modelLabel = edited ? null : videoModelLabel(video.model, catalogue) ?? (catalogue ? video.model : null);
  // The words the user wrote first, then what Postory wrote from them (the motion, the speech) and the model got ("which prompt we wrote"); the text the model got, when Postory rewrote them.
  const prompt = (detail?.prompt || video.prompt || "").trim();
  const sent = (detail?.sent_prompt || "").trim();
  const sentDiffers = !!sent && sent !== prompt;
  const prompts = (prompt || sentDiffers) ? (
    <div className="flex min-w-0 flex-col gap-4">
      {prompt && <ViewerPrompt text={prompt} testId="video-viewer-prompt"
        label={formatMessage({ id: "ai_video.chat.your_prompt", defaultMessage: "Your prompt" })} />}
      {sentDiffers && <ViewerPrompt text={sent} testId="video-viewer-sent"
        label={modelLabel
          ? formatMessage({ id: "ai_video.chat.sent_to_model", defaultMessage: "Sent to {model}" }, { model: modelLabel })
          : formatMessage({ id: "ai_video.chat.sent_to_model_any", defaultMessage: "Sent to the model" })} />}
    </div>
  ) : null;
  const waitLabel = formatMessage({ id: "chat.attach.delete_wait", defaultMessage: "Available when the agent finishes" });
  const skills = (detail?.skills ?? []).map((s) => s.name);
  const references = detail?.reference_videos ?? video.referenceVideos;
  const referenceSeconds = references.reduce((sum, r) => sum + (r.seconds ?? 0), 0);
  const audios = detail?.reference_audios ?? video.referenceAudios ?? [];
  const credits = detail?.credits_charged ?? video.generation?.creditsCharged ?? null;
  const hasSound = video.sound || model?.sound === "always";
  const downloadLabel = formatMessage({ id: "ai_video.chat.download", defaultMessage: "Download" });
  const deleteLabel = formatMessage({ id: "chat.media.delete_from_chat", defaultMessage: "Delete from chat" });
  const everywhereLabel = formatMessage({ id: "chat.media.delete_everywhere", defaultMessage: "Delete everywhere" });

  const facts = (
    <ViewerFacts testId="video-viewer-facts">
      {modelLabel && (
        <ViewerRow label={upscaled
          ? formatMessage({ id: "ai_video.upscale.with_label", defaultMessage: "Upscaled with" })
          : changed
            ? formatMessage({ id: "ai_video.change.with_label", defaultMessage: "Changed with" })
            : formatMessage({ id: "media_library.info_model", defaultMessage: "Model" })} testId="video-viewer-model">
          <span className="inline-flex items-center gap-1.5">
            {createElement(getVideoMakerIcon(videoMakerOf(video.model, catalogue)) ?? Clapperboard, { className: "size-3.5 shrink-0", "aria-hidden": true })}
            {modelLabel}
          </span>
        </ViewerRow>
      )}
      <ViewerRow label={formatMessage({ id: "ai_video.chat.length", defaultMessage: "Length" })} testId="video-viewer-length">
        {formatMessage({ id: "ai_video.chat.seconds", defaultMessage: "{n} s" }, { n: video.durationS })}
      </ViewerRow>
      <ViewerRow label={formatMessage({ id: "ai_image.aspect_label", defaultMessage: "Shape" })} testId="video-viewer-aspect">{aiVideoAspectLabel(video.aspect, intl)}</ViewerRow>
      <ViewerRow label={formatMessage({ id: "ai_image.resolution_label", defaultMessage: "Resolution" })} testId="video-viewer-resolution">{sizeText(video.resolution, video.width, video.height)}</ViewerRow>
      {source && changed && (
        <ViewerRow label={formatMessage({ id: "ai_video.change.from_label", defaultMessage: "Changed from" })} testId="video-viewer-changed-from">
          {videoEditSources([source], intl)}
        </ViewerRow>
      )}
      {source && upscaled && (
        <ViewerRow label={formatMessage({ id: "ai_video.upscale.from_label", defaultMessage: "Upscaled from" })} testId="video-viewer-upscaled-from">
          {videoEditSources([source], intl)}
          {source.width && source.height ? ` · ${source.width}×${source.height} → ${video.width && video.height ? `${video.width}×${video.height}` : video.resolution}` : ""}
        </ViewerRow>
      )}
      {!edited && !upscaled && !changed && (  // an edit keeps its clips' own sound, which the card does not know
        <ViewerRow label={formatMessage({ id: "ai_video.chat.sound_label", defaultMessage: "Sound" })} testId="video-viewer-sound">
          {hasSound
            ? formatMessage({ id: "ai_video.chat.sound_on", defaultMessage: "On" })
            : formatMessage({ id: "ai_video.chat.sound_off", defaultMessage: "Off" })}
        </ViewerRow>
      )}
      {(video.startFrame || video.endFrame) && (
        <ViewerRow label={formatMessage({ id: "ai_video.chat.frames", defaultMessage: "Frames" })} testId="video-viewer-frames">
          <VideoFrames video={video} testId="video-viewer-frame-list" only="frames" />
        </ViewerRow>
      )}
      {(video.referencePhotos?.length ?? 0) > 0 && (
        <ViewerRow label={formatMessage({ id: "ai_video.chat.reference_photos", defaultMessage: "Reference photos" })} testId="video-viewer-reference-photos">
          <VideoFrames video={video} testId="video-viewer-reference-photo-list" only="reference_photos" />
        </ViewerRow>
      )}
      {edited && video.referenceVideos.length > 0 && (
        <ViewerRow label={formatMessage({ id: "ai_video.edit.made_from_label", defaultMessage: "Made from" })} testId="video-viewer-sources">
          {videoEditLabel(video.referenceVideos, intl)} · {videoEditSources(video.referenceVideos, intl)}
        </ViewerRow>
      )}
      {!edited && !upscaled && !changed && references.length > 0 && (
        <ViewerRow label={formatMessage({ id: "ai_video.chat.reference", defaultMessage: "Reference" })} testId="video-viewer-reference">
          {formatMessage(
            { id: "ai_video.chat.reference_value", defaultMessage: "{count, plural, one {# video} other {# videos}} · {seconds} s" },
            { count: references.length, seconds: Math.round(referenceSeconds) },
          )}
          {referenceInputs && referenceInputs.length > 0 && (
            <span className="mt-1.5 block"><MediaAiInputs inputs={referenceInputs} testId="video-viewer-reference-list" /></span>
          )}
        </ViewerRow>
      )}
      {audios.length > 0 && (
        <ViewerRow label={formatMessage({ id: "ai_video.chat.audio", defaultMessage: "Audio" })} testId="video-viewer-audio">
          {intl.formatList(audios.map((a) => (a.name
            ? formatMessage({ id: "ai_video.chat.audio_value", defaultMessage: "{name} · {seconds} s" }, { name: a.name, seconds: Math.round(a.seconds ?? 0) })
            : formatMessage({ id: "ai_video.chat.seconds", defaultMessage: "{n} s" }, { n: Math.round(a.seconds ?? 0) }))), { type: "conjunction" })}
        </ViewerRow>
      )}
      {skills.length > 0 && (
        <ViewerRow label={formatMessage({ id: "ai_video.chat.skills", defaultMessage: "Skills" })} testId="video-viewer-skills">{intl.formatList(skills, { type: "conjunction" })}</ViewerRow>
      )}
      <VideoChargedRow credits={credits} />
    </ViewerFacts>
  );

  const deleteFromChat = async () => {
    if (!photo || !actions?.deleteVideo) return;
    setDeleting(true);
    try {
      await actions.deleteVideo(photo);
      onOpenChange(false);
    } catch (err) {
      toast.error(studioMutationError(
        err,
        formatMessage({ id: "ai_video.chat.delete_failed", defaultMessage: "Couldn't delete the video. Try again." }),
        formatMessage,
      ));
    } finally {
      setDeleting(false);
    }
  };
  // Below 1080p: Recreate in 1080p; any clip: Change; a clip a model made: Continue.
  const offersUpscale = !!actions && !!photo && !!video.url && canUpscale(video.width, video.height, video.model, catalogue);
  // Change: the clip into the composer with an edit model; the words are typed in the chat.
  const offersChange = !!actions?.compose && !!photo && !!video.url;
  const offersContinue = !!actions?.compose && !!video.videoN && !!video.url && !edited && !upscaled && !changed;
  const subtitle = [
    video.resolution,
    aiVideoAspectLabel(video.aspect, intl),
    video.durationS ? formatMessage({ id: "ai_video.chat.seconds", defaultMessage: "{n} s" }, { n: video.durationS }) : null,
    modelLabel,
  ].filter(Boolean).join(" · ");

  return (
    <MediaViewerDialog
      open={open}
      onOpenChange={onOpenChange}
      testId="video-viewer"
      onCloseAutoFocus={(event) => {
        if (editingOnClose.current) {
          editingOnClose.current = false;
          event.preventDefault();
          onEdit?.(); // after the viewer is gone: its card takes the focus
        } else onCloseAutoFocus?.(event);
      }}
      title={name}
      subtitle={subtitle}
      description={edited
        ? formatMessage({ id: "ai_video.edit.viewer_description", defaultMessage: "A video cut and joined from your clips, with no AI." })
        : formatMessage({ id: "ai_video.chat.viewer_description", defaultMessage: "A video made with AI, with the prompt and settings it was made with." })}
      items={video.url ? [{ key: video.url, url: video.url, video: true, alt: name, poster: video.posterUrl, width: video.width, height: video.height }] : []}
      index={0}
      videoRef={playerRef}
      autoPlay
      loop
      tools={(
        <>
          {photo?.url && (
            <ViewerTool label={downloadLabel} testId="video-viewer-download" onClick={() => void downloadPhoto(photo, name)}>
              <Download className="size-4" aria-hidden />
            </ViewerTool>
          )}
          {actions?.deleteVideo && photo && (
            <ViewerDeleteTool
              label={formatMessage({ id: "chat.media.delete", defaultMessage: "Delete" })}
              testId="video-viewer-delete-menu"
              disabled={disabled}
              busy={deleting}
              waitHint={waitLabel}
              options={[
                { label: deleteLabel, testId: "video-viewer-delete", onSelect: () => void deleteFromChat() },
                { label: everywhereLabel, testId: "video-viewer-delete-everywhere", onSelect: () => setDeletingEverywhere(true) },
              ]}
            />
          )}
        </>
      )}
      details={(prompts || facts) && (
        <div className="flex min-w-0 flex-col gap-5">
          {prompts}
          {facts}
        </div>
      )}
      primary={actions && photo && <AddToPostMenu photo={photo} placedOn={video.placedOn.map((place) => place.sessionPostId)} />}
      more={actions && photo && (
        <>
          {onEdit && (
            <ViewerMenuItem testId="video-viewer-edit" icon={<Pencil aria-hidden />} disabled={disabled} note={disabled ? waitLabel : null}
              onSelect={() => { editingOnClose.current = true; onOpenChange(false); }}
              label={formatMessage({ id: "ai_video.chat.edit", defaultMessage: "Edit" })} />
          )}
          {offersChange && (
            <ViewerMenuItem testId="video-viewer-change" icon={<Brush aria-hidden />} disabled={disabled}
              onSelect={() => { onOpenChange(false); if (!openUpgrade("video_editing")) actions.compose?.(changeVideoFill(photo, video.durationSeconds ?? null)); }}
              label={formatMessage({ id: "ai_video.change.action", defaultMessage: "Change" })} />
          )}
          {offersContinue && (
            <ViewerMenuItem testId="video-viewer-regenerate" icon={<RefreshCw aria-hidden />} disabled={disabled}
              onSelect={() => { onOpenChange(false); actions.compose?.(regenerateVideoFill(video, catalogue, intl)); }}
              label={formatMessage({ id: "ai_video.regenerate.action", defaultMessage: "Regenerate" })} />
          )}
          {offersContinue && (
            <ViewerMenuItem testId="video-viewer-continue" icon={<FastForward aria-hidden />} disabled={disabled}
              onSelect={() => { onOpenChange(false); actions.compose?.({ text: formatMessage({ id: "chat.video.continue_turn", defaultMessage: "Continue Video {n}: " }, { n: video.videoN }), videoOn: true }); }}
              label={formatMessage({ id: "ai_video.continue.action", defaultMessage: "Continue video" })} />
          )}
          {offersUpscale && (
            <ViewerMenuItem testId="video-viewer-upscale" icon={<RiHdLine aria-hidden />} disabled={disabled} onSelect={() => { if (!openUpgrade("video_editing")) setUpscaling(true) }}
              label={formatMessage({ id: "ai_video.upscale.title", defaultMessage: "Recreate in 1080p" })} />
          )}
          {video.url && (
            <SaveFrameMenu source={{ id: photo.id, url: video.url, name }} player={playerRef} testId="video-viewer-frame"
              compose={actions.compose ? (fill) => { onOpenChange(false); actions.compose?.(fill); } : undefined} />
          )}
          <ViewerMenuItem testId="video-viewer-add-element" disabled={addAsElement.busy} onSelect={() => void addAsElement.start({ chatPhotoId: photo.id })}
            icon={addAsElement.busy ? <Loader2 className="animate-spin" aria-hidden /> : <ElementsIcon aria-hidden />}
            label={formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" })} />
        </>
      )}
      // A turn runs: the server refuses a delete or a new start until it ends — said, as the photo viewer does.
      footnote={actions && disabled && (
        <p id="video-viewer-wait" className="text-xs text-dim" data-testid="video-viewer-wait">{waitLabel}</p>
      )}
    >
      {actions?.deleteVideo && photo && (
        <DeleteEverywhereDialog
          open={deletingEverywhere}
          onOpenChange={setDeletingEverywhere}
          kind="video"
          ids={[photo.id]}
          onDelete={async (options) => {
            await actions.deleteVideo?.(photo, options);
            onOpenChange(false);
          }}
        />
      )}
      {offersUpscale && actions && photo && video.url && (
        <UpscaleVideoDialog
          open={upscaling}
          onOpenChange={setUpscaling}
          video={{ kind: "chat_video", id: photo.id }}
          previewUrl={video.url}
          sessionId={actions.sessionId}
          onStarted={() => {
            onOpenChange(false);
            actions.reload();
            showNewest(UPSCALE_LINE);
          }}
        />
      )}
      {addAsElement.dialog}
    </MediaViewerDialog>
  );
}

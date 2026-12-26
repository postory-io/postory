"use client";

import { AudioLines, Clapperboard, ImagePlus, Loader2, Pencil, RotateCcw, SlidersHorizontal, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";

import { LimitWallButton } from "@/components/billing/plans/LimitWallButton";
import { VideoConfirmChargeNote } from "@/components/chat/cards/chatCardCharge";
import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { TrialNote, useTrialRefuses } from "@/components/billing/plans/TrialNote";
import { AiVideoDialog } from "@/components/media/AiVideoDialog";
import { videoGenerateLabel, videoMakeWithLabel, videoStartOnPhotoLabel, videoTryAgainLabel } from "@/components/chat/cards/videoCardPrice";
import { aiVideoFailureText, peopleVideoModel, videoLeftOutLines, videoModelLabel } from "@/components/media/aiVideoText";
import { VideoModelMark } from "@/components/media/VideoChips";
import { aiVideoPrice, choiceFor, type AiVideoChoice, type AiVideoComposerValue } from "@/components/media/useAiVideoForm";
import { Button } from "@/components/ui/button";
import { RiVoiceprintLine } from "@/components/ui/reactIconsSubset";
import { Textarea } from "@/components/ui/textarea";
import { Hint } from "@/components/ui/tooltip";
import { creditShortHint } from "@/components/billing/creditShortfall";
import { reportClientError } from "@/lib/reportClientError";
import { cn } from "@/lib/utils";
import { refitVideoPrompt, type AiVideoModels } from "@/services/aiVideos";
import type { ActionCard, ChatVideoCard, ChatVideoGeneration } from "@/types/session";

import { realPersonFill } from "./videoCardFills";
import { dropTiles, refsOf, refTiles, sameRefs, withRefs, type OfferRefs } from "./videoOfferRefs";
import { VideoOfferReferences } from "./VideoOfferReferences";
import { VideoFrames, videoMakingProps, VideoProgress, videoSpecParts, type VideoCardActions } from "./videoCardParts";
import { cardLimits, videoRunning, type VideoCardOverride, type VideoCardRun, type StartVideoInput } from "./videoCardRun";

/** What one press sends: the exact prompt, the settings and the references. */
interface Draft {
  prompt: string;
  model: string;
  choice: AiVideoChoice;
  refs: OfferRefs;
}

/** The Edit's draft: the references its `prompt` fits, and the last words the card or the user wrote with theirs. */
interface EditDraft extends Draft {
  fits: OfferRefs;
  /**
   * Every change is fitted from these, never from an earlier fit, so a place swapped in two steps reads as one swap;
   * back to their references, the words come back too.
   */
  written: Pick<Draft, "prompt" | "refs">;
}

const editOf = (d: Draft): EditDraft => ({ ...d, fits: d.refs, written: { prompt: d.prompt, refs: d.refs } });

/** How long the Edit waits for one more change of the references before the prompt is fitted to them. */
const REFIT_WAIT_MS = 900;

interface VideoConfirmOfferProps {
  card: ActionCard;
  video: ChatVideoCard;
  /** "Here in the chat", "For post 2". */
  where: string;
  catalogue: AiVideoModels | null;
  generation: ChatVideoGeneration | null;
  run: VideoCardRun;
  startedAt: number | null;
  start: (input: StartVideoInput) => Promise<void>;
  actions?: VideoCardActions;
  live: boolean;
  disabled: boolean;
  balance: number | null;
  onBuyCredits: (needed: number) => void;
  /** The card named a retired model and `video` is set to its replacement (`retiredCardSwitch`): its id and the lines said. */
  retired?: { from: string; notes: string[] } | null;
}

// provider_error / storage_unavailable: OpenRouter's 5xx or 429 at the submit, the store — the back's own retryable ones
// (pipeline._RETRYABLE, part 2 failed on a 520 with no Try again).
const RETRYABLE: ReadonlySet<string> = new Set(["timeout", "provider_error", "storage_unavailable", "provider_unavailable", "queue_unavailable", "internal_error", "provider_failed", "output_flagged", "start_failed"]);
const CHIP = "inline-flex h-6 max-w-full items-center gap-1.5 rounded-md bg-seg-track px-2 text-xs text-ink";
const REMOVE = "tap-target -mr-1 shrink-0 rounded p-0.5 text-dim hover:bg-panel hover:text-ink";
const LINK = "tap-target shrink-0 text-xs text-spot-text hover:underline disabled:opacity-50";

/**
 * A costly model's video offer ("is really expensive — so
 * there are no mistakes"): before anything is made the card shows the exact prompt the model
 * gets and its settings, with "Generate · up to N credits" and Edit. Edit turns the prompt into
 * a text box, lets Settings change the model, length, quality, shape and sound (the price
 * follows) and the references change (a forgotten voice, a wrong place) — the prompt is then
 * fitted to them and shown before Generate; the edited prompt is sent as it is. Not pressing is the no. After the press the card
 * follows the video as the plain offer does.
 */
export function VideoConfirmOffer({
  card, video: offered, where, catalogue, generation, run, startedAt, start, actions, live, disabled, balance, onBuyCredits, retired = null,
}: VideoConfirmOfferProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const base: Draft = {
    prompt: offered.sentPrompt || offered.prompt,
    model: offered.model,
    choice: { aspect: offered.aspect, duration: offered.durationS, resolution: offered.resolution, sound: offered.sound },
    refs: refsOf(offered),
  };
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<EditDraft>(() => editOf(base));
  // What the last press sent: the card shows it while it is made, and Try again sends it again.
  const [sent, setSent] = useState<Draft | null>(null);
  // The last press started it on a character's photo: Try again and an edit keep that photo as its start.
  const [framed, setFramed] = useState<VideoCardOverride | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  // The prompt could not be fitted to the new references: the user is told to edit it.
  const [unfitted, setUnfitted] = useState(false);
  const [picking, setPicking] = useState(false);
  const [settingsMounted, setSettingsMounted] = useState(false);
  const rootRef = useRef<HTMLElement>(null);
  const editRef = useRef<HTMLButtonElement>(null);
  const handBack = useRef<"edit" | "root" | null>(null);

  const shown = editing ? draft : sent ?? base;
  // The clip with the references shown: what every line of the card and the press read.
  const video = withRefs(offered, shown.refs);
  const model = catalogue?.models.find((m) => m.id === shown.model) ?? null;
  const modelLabel = model?.label ?? videoModelLabel(shown.model, catalogue) ?? shown.model;
  const referenceSeconds = video.referenceVideos.reduce((sum, r) => sum + (r.seconds ?? 0), 0);
  const onPhoto = !!framed && shown.model === framed.model;
  const computed = model ? aiVideoPrice(model, shown.choice, !!video.startFrame || onPhoto, referenceSeconds) : null;
  // The card's own price until a setting changes it.
  const like = (d: Draft) => shown.model === d.model && JSON.stringify(shown.choice) === JSON.stringify(d.choice) && sameRefs(shown.refs, d.refs);
  const unchanged = like(base);
  // An old try on a retired model priced that model, not its replacement.
  const tried = generation && !(retired && (generation.model ?? retired.from) === retired.from) ? generation.priceCredits : 0;
  const price = onPhoto ? computed : (like(sent ?? base) && tried) || (unchanged ? video.priceCredits : computed);
  // The trial refuses this price at the press: said on the card first, in place of the credits line.
  const trialRefuses = useTrialRefuses("video")(price);
  const short = !trialRefuses && typeof balance === "number" && price !== null && balance < price;
  const photosLeftOut = !!model && !model.takes_reference_photos && (video.referencePhotos?.length ?? 0) > 0;
  const audios = video.referenceAudios ?? [];
  const audioLeftOut = !!model && !model.takes_reference_audio && audios.length > 0;
  // A voice's sample by its element's name; the rest are the chat's own audio.
  const voiceAt = (index: number) => video.elementMap?.find((e) => e.audios?.includes(index + 1));
  const voices = [...new Set(audios.flatMap((_, index) => voiceAt(index)?.name ?? []))];
  const ownAudios = audios.filter((_, index) => !voiceAt(index));
  // A clip that starts or ends on a photo takes no references.
  const onFrame = !!video.startFrame || !!video.endFrame || onPhoto;
  const takesRefs = !!model && !onFrame && (model.takes_reference_photos || model.takes_reference_audio || model.takes_reference_video);
  const fitting = editing && !sameRefs(draft.refs, draft.fits);

  const running = videoRunning(generation);
  const failedCode = generation?.status === "failed" ? generation.errorCode ?? "internal_error" : null;
  const refusedCode = run.kind === "refused" ? run.code : null;
  const reason = refusedCode ?? failedCode;
  const starting = run.kind === "starting";
  const canStart = !!actions && live && !running && !starting && generation?.status !== "succeeded";
  const offerAgain = canStart && (!reason || RETRYABLE.has(reason) || refusedCode !== null);
  // The model refused a real person: the person drawn first from words on Seedream, put in the composer.
  const personFill = reason === "real_person_refused" && actions?.compose ? realPersonFill(video, intl) : null;
  const drawPerson = personFill ? () => actions?.compose?.(personFill) : null;

  const changeRefs = (refs: OfferRefs) => {
    setUnfitted(false);
    setDraft((d) => (sameRefs(refs, d.written.refs) ? { ...d, refs, fits: refs, prompt: d.written.prompt } : { ...d, refs }));
  };
  /** Edit opens on what the card shows; `drop` (a chip's ×) takes the voices, or the other audio, off with it. */
  const edit = (drop?: "voice" | "audio") => {
    const gone = drop ? refTiles(shown.refs).filter((t) => t.audios.length > 0 && !!t.element === (drop === "voice")) : [];
    setUnfitted(false);
    setDraft({ ...editOf(shown), refs: dropTiles(shown.refs, gone) });
    setEditing(true);
  };

  // The prompt fitted to changed references, once the user is done picking for a moment.
  const { refs: draftRefs, written, model: draftModel } = draft;
  useEffect(() => {
    if (!fitting || picking) return;
    const abort = new AbortController();
    const timer = setTimeout(() => {
      refitVideoPrompt({ model: draftModel, prompt: written.prompt, before: written.refs, after: draftRefs, continueVideo: offered.continueVideo }, abort.signal)
        .catch((err) => {
          if (!abort.signal.aborted) reportClientError("fit the video prompt to its references", err);
          return null;
        })
        .then((prompt) => {
          if (abort.signal.aborted) return;
          setUnfitted(!prompt);
          setDraft((d) => ({ ...d, fits: draftRefs, ...(prompt ? { prompt } : {}) }));
        });
    }, REFIT_WAIT_MS);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [fitting, picking, draftRefs, draftModel, written, offered.continueVideo]);

  // Focus goes to what replaces the control that vanished.
  useEffect(() => {
    if (handBack.current === "edit") editRef.current?.focus();
    else if (handBack.current === "root") rootRef.current?.focus();
    handBack.current = null;
  }, [editing, starting]);

  const overrideFor = (d: Draft): VideoCardOverride => {
    const m = catalogue?.models.find((x) => x.id === d.model);
    return {
      model: d.model, aspect: d.choice.aspect, durationS: d.choice.duration, resolution: d.choice.resolution, sound: d.choice.sound,
      endFrame: m && !m.frames.includes("last_frame") ? null : video.endFrame,
      // A model that can't put a photo into the clip gets none: the card says they are left out.
      referencePhotos: m && !m.takes_reference_photos ? [] : video.referencePhotos,
      // Nor audio a model that follows none: said on the card.
      referenceAudios: m && !m.takes_reference_audio ? [] : audios,
      prompt: d.prompt, promptAsIs: true,
    };
  };
  const press = (d: Draft) => {
    if (!actions) return;
    // On the character's photo still: Try again sends that start as it was; an edited one keeps the photo.
    const keep = framed && d.model === framed.model ? framed : null;
    const override = keep && d.prompt === keep.prompt ? keep
      : keep ? { ...overrideFor(d), startFrame: keep.startFrame, endFrame: null, referencePhotos: [], referenceVideos: [] } : overrideFor(d);
    if (!keep) setFramed(null);
    setSent({ prompt: d.prompt, model: d.model, choice: d.choice, refs: d.refs });
    setEditing(false);
    handBack.current = "root";
    void start({ video, sessionId: actions.sessionId, offerId: card.offerId ?? null, override });
  };

  // The model refused a real person: the same prompt with the model that takes one and everything the clip carries
  // (HappyWan for photos, clips and a voice), its nearest settings. None where no model does: a clip without the logo
  // is not the one asked for.
  const peopleModel = reason === "real_person_refused" ? peopleVideoModel(catalogue) : null;
  const people = reason === "real_person_refused"
    ? peopleVideoModel(catalogue, { photos: video.referencePhotos?.length, videos: video.referenceVideos.length, audios: audios.length }) : null;
  const peopleDraft: Draft | null = people ? { ...shown, model: people.id, choice: choiceFor(people, shown.choice) } : null;
  const peoplePrice = people && peopleDraft ? aiVideoPrice(people, peopleDraft.choice, !!video.startFrame, referenceSeconds) : null;
  // A character element's photo in it: one click starts the video ON that photo with the people model —
  // the photo its start frame, no reference photos, the user's own words written again (not the checked prompt as it is).
  const character = video.elementMap?.find((e) => e.category === "character" && e.photos.length > 0);
  const characterPhoto = character ? video.referencePhotos[character.photos[0] - 1] ?? null : null;
  const peopleFrame = peopleModel && !people && characterPhoto && !video.startFrame && !audios.length
    && peopleModel.frames.includes("first_frame") ? peopleModel : null;
  const peopleFrameChoice = peopleFrame ? choiceFor(peopleFrame, shown.choice) : null;
  const peopleFramePrice = peopleFrame && peopleFrameChoice ? aiVideoPrice(peopleFrame, peopleFrameChoice, true) : null;
  const startOnPhoto = () => {
    if (!actions || !peopleFrame || !peopleFrameChoice || !characterPhoto) return;
    const override: VideoCardOverride = {
      model: peopleFrame.id, aspect: peopleFrameChoice.aspect, durationS: peopleFrameChoice.duration,
      resolution: peopleFrameChoice.resolution, sound: peopleFrameChoice.sound,
      startFrame: characterPhoto, endFrame: null, referencePhotos: [], referenceVideos: [], prompt: video.prompt, promptAsIs: false,
    };
    setFramed(override);
    setSent({ prompt: video.prompt, model: peopleFrame.id, choice: peopleFrameChoice, refs: shown.refs });
    handBack.current = "root";
    void start({ video, sessionId: actions.sessionId, offerId: card.offerId ?? null, override });
  };
  // How many of the model's reference photos the clip fills, with an element's among them: "3 of 9 reference photos".
  const photoCount = video.referencePhotos?.length ?? 0;
  const showCount = !!model?.takes_reference_photos && photoCount > 0 && !!video.elementMap?.some((e) => e.photos.length > 0);
  // Why an element's files are not in it — said for the card's own model (another one picked: the lines above).
  const leftOutLines = unchanged ? videoLeftOutLines(video.leftOut, { modelId: shown.model, side: video.endFrame && !video.startFrame ? "end" : "start", catalogue, intl }) : [];

  const trimmed = draft.prompt.trim();
  const shortHint = (cost: number | null) => creditShortHint(intl, cost, balance);

  const title = running
    ? formatMessage({ id: "ai_video.confirm.making", defaultMessage: "Generating" })
    : reason
      ? formatMessage({ id: "ai_video.confirm.not_made", defaultMessage: "Not generated" })
      : formatMessage({ id: "ai_video.confirm.ready", defaultMessage: "Ready to generate" });
  const settingsValue: AiVideoComposerValue = { model: draft.model, choice: draft.choice, references: [] };

  return (
    <section
      ref={rootRef}
      tabIndex={-1}
      data-testid="action-video-offer"
      data-confirm="true"
      data-status={running ? "running" : reason ? "failed" : editing ? "editing" : "offer"}
      aria-label={title}
      className={cn("my-1.5 w-full rounded-xl border border-line2 bg-panel shadow-card outline-none", !running && "max-w-[88%]")}
    >
      <header className="flex items-center gap-2 border-b border-line2 px-4 py-2.5">
        {model ? <VideoModelMark model={model} className="size-4 shrink-0" /> : <Clapperboard className="size-4 shrink-0 text-faint" aria-hidden />}
        <span className="min-w-0 truncate text-sm">
          <span className="font-medium text-ink">{title}</span>
          <span className="text-dim"> · {modelLabel}</span>
        </span>
        <span className="ml-auto shrink-0 text-xs text-faint" data-testid="video-offer-where">{where}</span>
      </header>

      <div className="border-b border-line2 bg-card px-4 py-3">
        {editing ? (
          <>
            <label htmlFor={`video-confirm-prompt-${card.offerId ?? "card"}`} className="mb-1.5 block text-xs text-dim">
              {formatMessage({ id: "ai_video.confirm.prompt_label", defaultMessage: "Prompt" })}
            </label>
            <Textarea
              id={`video-confirm-prompt-${card.offerId ?? "card"}`}
              data-testid="video-confirm-prompt-input"
              autoFocus
              rows={6}
              maxLength={catalogue?.models.find((m) => m.id === draft.model)?.prompt_max ?? catalogue?.prompt_max ?? 2000}
              value={draft.prompt}
              readOnly={fitting}
              aria-busy={fitting}
              onChange={(e) => setDraft(editOf({ ...draft, prompt: e.target.value }))}
              className="field-sizing-content min-h-32 max-h-80 bg-panel px-3 py-2.5 leading-relaxed read-only:text-dim"
            />
            <p className="mt-1.5 flex items-center gap-1.5 text-xs text-dim empty:hidden" role="status" data-testid="video-confirm-fitting">
              {fitting && !picking ? (
                <>
                  <Loader2 className="size-3.5 animate-spin" aria-hidden />
                  {formatMessage({ id: "ai_video.confirm.fitting", defaultMessage: "Updating the prompt to match the references" })}
                </>
              ) : unfitted ? formatMessage({ id: "ai_video.confirm.unfitted", defaultMessage: "The prompt wasn't updated. Edit it to match the references." }) : null}
            </p>
            {takesRefs && model && (
              <div className="mt-3">
                <VideoOfferReferences
                  refs={draft.refs} onChange={changeRefs} model={model} continued={offered.continueVideo?.id ?? null}
                  disabled={starting} onPicking={setPicking}
                />
              </div>
            )}
          </>
        ) : (
          <PromptText prompt={shown.prompt} label={formatMessage({ id: "ai_video.confirm.prompt_label", defaultMessage: "Prompt" })} />
        )}
      </div>

      <div className="flex flex-col gap-3 px-4 py-3">
        <div className="flex flex-wrap items-center gap-1.5" data-testid="video-confirm-settings">
          {/* The Edit shows the references as tiles above, each with its ×. */}
          {!(editing && takesRefs) && <VideoFrames video={photosLeftOut ? { ...video, referencePhotos: [] } : video} testId="video-offer-frames" />}
          {videoSpecParts({ model: shown.model, durationS: shown.choice.duration, aspect: shown.choice.aspect, resolution: shown.choice.resolution, sound: shown.choice.sound }, catalogue, intl, { full: true })
            .map((part) => <span key={part} className={CHIP}>{part}</span>)}
          {showCount && model && (
            <span className={CHIP} data-testid="video-confirm-reference-count">
              {formatMessage(
                { id: "ai_video.confirm.reference_count", defaultMessage: "{count} of {max} reference photos" },
                { count: photoCount, max: model.max_reference_photos },
              )}
            </span>
          )}
          {/* A chat clip it follows by its number, as the words name it: "Follows Video 6 · 8 s". */}
          {video.referenceVideos.filter((ref) => ref.n && ref.id !== video.continueVideo?.id).map((ref) => (
            <span key={ref.id} className={CHIP} data-testid="video-confirm-reference-n">
              {formatMessage(
                { id: "ai_video.confirm.follows_video", defaultMessage: "Follows Video {n}{seconds, plural, =0 {} other { · # s}}" },
                { n: ref.n, seconds: Math.ceil(ref.seconds ?? 0) },
              )}
            </span>
          ))}
          {video.referenceVideos.some((ref) => !ref.n) && (
            <span className={CHIP} data-testid="video-confirm-references">
              {formatMessage(
                { id: "ai_video.confirm.references", defaultMessage: "{n, plural, one {Reference video} other {# reference videos}}{seconds, plural, =0 {} other { · # s}}" },
                { n: video.referenceVideos.filter((ref) => !ref.n).length, seconds: Math.ceil(video.referenceVideos.filter((ref) => !ref.n).reduce((sum, ref) => sum + (ref.seconds ?? 0), 0)) },
              )}
            </span>
          )}
          {video.continueVideo && (
            <span className={CHIP} data-testid="video-confirm-continues">
              <Clapperboard className="size-3.5 shrink-0" aria-hidden />
              {video.continueVideo.n
                ? formatMessage({ id: "ai_video.confirm.continues", defaultMessage: "Continues Video {n}" }, { n: video.continueVideo.n })
                : formatMessage({ id: "ai_video.confirm.continues_clip", defaultMessage: "Continues a video" })}
            </span>
          )}
          {ownAudios.length > 0 && !audioLeftOut && !(editing && takesRefs) && (
            <span className={CHIP} data-testid="video-confirm-audio">
              <AudioLines className="size-3.5 shrink-0" aria-hidden />
              <span className="max-w-40 truncate">
                {ownAudios.every((a) => a.n)
                  ? formatMessage({ id: "ai_video.confirm.music", defaultMessage: "Music: {names}" }, { names: ownAudios.map((a) => formatMessage({ id: "ai_video.confirm.audio_number", defaultMessage: "Audio {n}" }, { n: a.n })).join(", ") })
                  : ownAudios.length === 1 && ownAudios[0].name
                  ? ownAudios[0].name
                  : formatMessage({ id: "ai_video.confirm.audios", defaultMessage: "{n, plural, one {Audio} other {# audio files}}" }, { n: ownAudios.length })}
              </span>
              {offerAgain && (
                <button type="button" className={REMOVE} data-testid="video-confirm-audio-remove" onClick={() => edit("audio")}
                  aria-label={formatMessage({ id: "ai_video.confirm.remove_audio", defaultMessage: "Remove the audio" })}>
                  <X className="size-3.5" aria-hidden />
                </button>
              )}
            </span>
          )}
          {voices.length > 0 && !audioLeftOut && !(editing && takesRefs) && (
            <span className={CHIP} data-testid="video-confirm-voice">
              <RiVoiceprintLine className="size-3.5 shrink-0" aria-hidden />
              <span className="max-w-40 truncate">
                {formatMessage({ id: "ai_video.confirm.voice", defaultMessage: "Voice: {names}" }, { names: intl.formatList(voices, { type: "conjunction" }) })}
              </span>
              {offerAgain && (
                <button type="button" className={REMOVE} data-testid="video-confirm-voice-remove" onClick={() => edit("voice")}
                  aria-label={formatMessage({ id: "ai_video.confirm.remove_voice", defaultMessage: "Remove the voice" })}>
                  <X className="size-3.5" aria-hidden />
                </button>
              )}
            </span>
          )}
          {editing && (
            <Button
              type="button" size="sm" variant="outline" className="h-7 text-xs" data-testid="video-confirm-settings-open"
              onClick={() => { setSettingsMounted(true); setSettingsOpen(true); }}
            >
              <SlidersHorizontal className="size-3.5" aria-hidden />
              {formatMessage({ id: "ai_video.confirm.settings", defaultMessage: "Settings" })}
            </Button>
          )}
        </div>

        {retired && !sent && !running && retired.notes.map((line) => (
          <p key={line} className="text-xs text-dim" data-testid="video-confirm-retired">{line}</p>
        ))}

        {photosLeftOut && model && (
          <p className="text-xs text-dim" data-testid="video-confirm-photos-left-out">
            {formatMessage(
              { id: "ai_video.reference_photos_left_out", defaultMessage: "{model} can't put photos into a video, so the reference photos are left out — edit the prompt if it mentions them." },
              { model: model.label },
            )}
          </p>
        )}

        {leftOutLines.map((line) => (
          <p key={line} className="text-xs text-dim" data-testid="video-confirm-element-left-out">{line}</p>
        ))}

        {audioLeftOut && model && (
          <p className="text-xs text-dim" data-testid="video-confirm-audio-left-out">
            {formatMessage(
              { id: "ai_video.reference_audio_left_out", defaultMessage: "{model} can't follow audio, so the audio is left out." },
              { model: model.label },
            )}
          </p>
        )}

        {running && generation ? (
          <VideoProgress status={generation.status} startedAt={startedAt} testId="video-offer-running" photoUrl={video.startFrame?.url} {...videoMakingProps(video, generation, catalogue)} />
        ) : null}

        <div aria-live="polite" className="text-xs empty:hidden">
          {reason ? (
            <p className="text-destructive" data-testid="video-offer-failed">{aiVideoFailureText(reason, intl, { model: generation?.model ?? shown.model, catalogue, ...cardLimits(run, generation) })}</p>
          ) : canStart && short ? (
            <p className="text-dim" data-testid="video-offer-short">
              {formatMessage({ id: "ai_video.chat.short", defaultMessage: "Not enough credits for this video." })}
            </p>
          ) : null}
        </div>

        {trialRefuses && canStart && !reason && <TrialNote kind="video" price={price} />}

        {(canStart || starting) ? (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
            {people && peopleDraft && peoplePrice !== null && !editing ? (
              <Hint content={shortHint(peoplePrice)}>
                <Button type="button" size="sm" variant="accent" data-testid="video-offer-people" disabled={disabled || starting || (typeof balance === "number" && balance < peoplePrice)} onClick={() => press(peopleDraft)}>
                  {starting ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Clapperboard className="size-3.5" aria-hidden />}
                  {videoMakeWithLabel(people.label, peoplePrice, intl)}
                </Button>
              </Hint>
            ) : peopleFrame && peopleFramePrice !== null && !editing ? (
              <Hint content={shortHint(peopleFramePrice)}>
                <Button type="button" size="sm" variant="accent" data-testid="video-offer-people-frame" disabled={disabled || starting || (typeof balance === "number" && balance < peopleFramePrice)} onClick={startOnPhoto}>
                  {starting ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Clapperboard className="size-3.5" aria-hidden />}
                  {videoStartOnPhotoLabel(peopleFrame.label, peopleFramePrice, intl)}
                </Button>
              </Hint>
            ) : (editing || offerAgain || starting) && (
              <Hint content={trialRefuses ? undefined : shortHint(price)}>
              <Button
                type="button" size="sm" variant={reason && !editing ? "outline" : "accent"} data-testid="video-offer-generate"
                disabled={disabled || starting || short || trialRefuses || price === null || (editing && (!trimmed || fitting))}
                onClick={() => press(editing ? { ...draft, prompt: trimmed } : shown)}
              >
                {starting ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : reason && !editing ? <RotateCcw className="size-3.5" aria-hidden /> : <Clapperboard className="size-3.5" aria-hidden />}
                {reason && !editing && price !== null
                  ? videoTryAgainLabel(price, intl)
                  : videoGenerateLabel(price, intl)}
              </Button>
              </Hint>
            )}
            {drawPerson && !editing && (
              <Button type="button" size="sm" variant="outline" data-testid="video-offer-draw-person" disabled={disabled || starting} onClick={drawPerson}>
                <ImagePlus className="size-3.5" aria-hidden />
                {formatMessage({ id: "ai_video.choice.draw_person", defaultMessage: "Create the character from words" })}
              </Button>
            )}
            {editing ? (
              <Button
                type="button" size="sm" variant="ghost" data-testid="video-confirm-cancel" disabled={starting}
                onClick={() => { setEditing(false); handBack.current = "edit"; }}
              >
                {formatMessage({ id: "ai_video.confirm.cancel", defaultMessage: "Cancel" })}
              </Button>
            ) : (
              <Button
                ref={editRef} type="button" size="sm" variant="outline" data-testid="video-confirm-edit" disabled={disabled || starting}
                onClick={() => edit()}
              >
                <Pencil className="size-3.5" aria-hidden />
                {formatMessage({ id: "ai_video.confirm.edit", defaultMessage: "Edit" })}
              </Button>
            )}
            {short && price !== null && (
              <button type="button" data-testid="video-offer-buy-credits" className={LINK} onClick={() => onBuyCredits(Math.ceil(price - (balance as number)))}>
                <NextStepLabel />
              </button>
            )}
            {!starting && <LimitWallButton code={reason} className={LINK} testId="video-offer-start-plan" />}
            {!reason && <VideoConfirmChargeNote price={price} />}
          </div>
        ) : !running && !reason && !starting ? (
          <p className="text-xs text-faint" data-testid="video-confirm-idle">
            {formatMessage({ id: "ai_video.confirm.not_started", defaultMessage: "Not generated." })}
          </p>
        ) : null}
      </div>

      {settingsMounted && (
        <AiVideoDialog
          mode="settings"
          open={settingsOpen}
          onOpenChange={setSettingsOpen}
          value={settingsValue}
          hasPhotos={!!video.startFrame}
          description={formatMessage({ id: "ai_video.confirm.settings_description", defaultMessage: "Change what this video is made with. Done brings you back to the prompt." })}
          onChange={(next) => setDraft((d) => ({ ...d, model: next.model, choice: next.choice }))}
        />
      )}
    </section>
  );
}

/**
 * The prompt as the model gets it, whole: it is what the user approves (a fade or a clamp hid most
 * of it and read as broken). A rare very long one scrolls in its own box — never `overscroll-contain`:
 * in the transcript it kept the wheel over even a short prompt, and the chat stopped scrolling.
 */
function PromptText({ prompt, label }: { prompt: string; label: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <h3 className="text-xs text-dim">{label}</h3>
      <p
        tabIndex={0}
        aria-label={label}
        data-testid="video-offer-prompt"
        className="max-h-80 overflow-y-auto whitespace-pre-wrap text-[15px] leading-relaxed text-ink [overflow-wrap:anywhere] outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {prompt}
      </p>
    </div>
  );
}

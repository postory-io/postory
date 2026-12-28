"use client";

import { Check, ChevronDown, Clapperboard, ImagePlus, Loader2, Pencil, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useIntl } from "react-intl";

import { LimitWallButton } from "@/components/billing/plans/LimitWallButton";
import { VideoConfirmChargeNote } from "@/components/chat/cards/chatCardCharge";
import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { TrialNote, useTrialRefuses } from "@/components/billing/plans/TrialNote";
import { AiVideoDialog } from "@/components/media/AiVideoDialog";
import { videoGenerateLabel, videoMakeWithLabel, videoStartOnPhotoLabel, videoTryAgainLabel } from "@/components/chat/cards/videoCardPrice";
import { aiVideoFailureText, peopleVideoModel, videoLeftOutLines, videoModelLabel } from "@/components/media/aiVideoText";
import { VideoModelMark } from "@/components/media/VideoChips";
import { aiVideoPrice, choiceFor, referenceSeconds, type AiVideoChoice, type AiVideoComposerValue } from "@/components/media/useAiVideoForm";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Hint } from "@/components/ui/tooltip";
import { creditShortHint } from "@/components/billing/creditShortfall";
import { reportClientError } from "@/lib/reportClientError";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/apiError";
import { AI_VIDEO_START_REFUSALS } from "@/components/media/aiVideoText";
import { refitVideoPrompt, type AiVideoModels } from "@/services/aiVideos";
import type { ActionCard, ChatVideoCard, ChatVideoGeneration } from "@/types/session";

import { realPersonFill } from "./videoCardFills";
import { refsOf, refTiles, sameRefs, takenRefs, withRefs, type OfferRefs } from "./videoOfferRefs";
import { VideoOfferReferences } from "./VideoOfferReferences";
import { referencePicks, videoMakingProps, VideoProgress, videoSpecParts, type VideoCardActions } from "./videoCardParts";
import { cardLimits, videoRunning, type VideoCardOverride, type VideoCardRun, type StartVideoInput } from "./videoCardRun";

/** What one press sends: the exact prompt, the settings and what it is made from. */
interface Draft {
  prompt: string;
  model: string;
  choice: AiVideoChoice;
  refs: OfferRefs;
  /** `false`: the user's own words, written into a prompt again (a start on a character's photo). */
  asIs?: boolean;
}

/** The user's changes: the references its `prompt` fits, and the last words the card or the user wrote with theirs. */
interface EditDraft extends Draft {
  fits: OfferRefs;
  /**
   * Every change is fitted from these, never from an earlier fit, so a place swapped in two steps reads as one swap;
   * back to their references, the words come back too.
   */
  written: Pick<Draft, "prompt" | "refs">;
}

/** How long the card waits for one more change of the references before the prompt is fitted to them. */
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
  /** A made video's Edit (`VideoNewTake`): the card is a new clip's, closed by Cancel. */
  take?: { title: string; notes: string[]; onClose: () => void } | null;
}

// provider_error / storage_unavailable: OpenRouter's 5xx or 429 at the submit, the store — the back's own retryable ones
// (pipeline._RETRYABLE, part 2 failed on a 520 with no Try again).
const RETRYABLE: ReadonlySet<string> = new Set(["timeout", "provider_error", "storage_unavailable", "provider_unavailable", "queue_unavailable", "internal_error", "provider_failed", "output_flagged", "start_failed"]);
const CHIP = "inline-flex h-7 max-w-full items-center gap-1.5 rounded-md bg-seg-track px-2 text-xs text-ink";
const CHIP_BUTTON = "tap-target cursor-pointer outline-none transition-colors hover:bg-line2 focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50";
const LINK = "tap-target shrink-0 text-xs text-spot-text hover:underline disabled:opacity-50";

const sameChoice = (a: AiVideoChoice, b: AiVideoChoice) =>
  a.aspect === b.aspect && a.duration === b.duration && a.resolution === b.resolution && a.sound === b.sound;

/**
 * A costly model's video offer ("is really expensive — so
 * there are no mistakes"): before anything is made the card shows what the clip is made from (the clip it follows, its
 * photos, characters, voices), the exact prompt the model gets and its settings, with "Generate · up to N credits".
 * Everything on it changes where it stands ("…"): a
 * file comes off by its × or goes in by "+", a click on a setting opens the settings, one on the prompt writes in it.
 * What the model picked can't take is faded and said, the price follows, and the prompt is fitted to the files and shown
 * before Generate. Not pressing is the no. While it is made the same card stands still; a made video's Edit opens it again.
 */
export function VideoConfirmOffer({
  card, video: offered, where, catalogue, generation, run, startedAt, start, actions, live, disabled, balance, onBuyCredits, retired = null, take = null,
}: VideoConfirmOfferProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const base: Draft = {
    prompt: offered.sentPrompt || offered.prompt,
    model: offered.model,
    choice: { aspect: offered.aspect, duration: offered.durationS, resolution: offered.resolution, sound: offered.sound },
    refs: refsOf(offered),
  };
  // The user's changes; none: the card shows what it was offered, or what the last press sent.
  const [draft, setDraft] = useState<EditDraft | null>(null);
  // The prompt is a text box.
  const [writing, setWriting] = useState(false);
  // What the last press sent: the card shows it while it is made, and Try again sends it again.
  const [sent, setSent] = useState<Draft | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Why the prompt was not fitted to the new files: a file's own refusal by its code, else the user is told to edit it.
  const [unfitted, setUnfitted] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [settingsMounted, setSettingsMounted] = useState(false);
  const rootRef = useRef<HTMLElement>(null);
  const editRef = useRef<HTMLButtonElement>(null);
  const handBack = useRef<"edit" | "root" | null>(null);

  const modelOf = (id: string) => catalogue?.models.find((m) => m.id === id) ?? null;
  const takenOf = (d: Pick<Draft, "model" | "refs">) => takenRefs(d.refs, modelOf(d.model)).refs;
  const editOf = (d: Draft): EditDraft => {
    const refs = takenOf(d);
    return { ...d, fits: refs, written: { prompt: d.prompt, refs } };
  };
  const editing = draft !== null || writing;
  const shown: Draft = draft ?? sent ?? base;
  const model = modelOf(shown.model);
  const { refs: used, left } = useMemo(() => takenRefs(shown.refs, model), [shown.refs, model]);
  // The clip with the files the model takes: what every line of the card and the press read.
  const video = withRefs(offered, used);
  const modelLabel = model?.label ?? videoModelLabel(shown.model, catalogue) ?? shown.model;
  const priceOf = (d: Draft) => {
    const m = modelOf(d.model);
    const refs = takenOf(d);
    return m ? aiVideoPrice(m, d.choice, !!refs.start, referenceSeconds(refs.videos)) : null;
  };
  // What the clips it follows add to the price — HappyWan bills their seconds as the video's own ("…").
  // A clip carried on has no "without".
  const priced = priceOf(shown);
  const withoutClips = model && used.videos.length && !offered.continueVideo ? aiVideoPrice(model, shown.choice, !!used.start) : null;
  const clipsAdd = priced !== null && withoutClips !== null ? priced - withoutClips : 0;
  // The card's own price until something on it changes.
  const unchanged = shown.model === base.model && sameChoice(shown.choice, base.choice) && sameRefs(shown.refs, base.refs);
  // An old try on a retired model priced that model, not its replacement.
  const tried = generation && !(retired && (generation.model ?? retired.from) === retired.from) ? generation.priceCredits : 0;
  const price = unchanged ? tried || video.priceCredits : priceOf(shown);
  // The trial refuses this price at the press: said on the card first, in place of the credits line.
  const trialRefuses = useTrialRefuses("video")(price);
  const short = !trialRefuses && typeof balance === "number" && price !== null && balance < price;
  const fitting = !!draft && !sameRefs(used, draft.fits);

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

  const change = (next: Partial<Pick<Draft, "refs" | "model" | "choice">>) => {
    setUnfitted(null);
    setDraft((now) => {
      const d = { ...(now ?? editOf(shown)), ...next };
      const refs = takenOf(d);
      return sameRefs(refs, d.written.refs) ? { ...d, fits: refs, prompt: d.written.prompt } : d;
    });
  };
  const write = () => {
    setDraft((now) => now ?? editOf(shown));
    setWriting(true);
  };
  const cancel = () => {
    if (take) return take.onClose();
    setDraft(null);
    setWriting(false);
    setUnfitted(null);
    handBack.current = "edit";
  };

  // The prompt fitted to changed files, once the user is done picking for a moment.
  const written = draft?.written;
  const draftModel = draft?.model;
  useEffect(() => {
    if (!fitting || picking || !written || !draftModel) return;
    const abort = new AbortController();
    const timer = setTimeout(() => {
      let refusal = "";
      refitVideoPrompt({ model: draftModel, prompt: written.prompt, before: written.refs, after: used, continueVideo: offered.continueVideo }, abort.signal)
        .catch((err) => {
          if (abort.signal.aborted) return null;
          if (err instanceof ApiError && err.code && AI_VIDEO_START_REFUSALS.has(err.code)) refusal = err.code;
          else reportClientError("fit the video prompt to its references", err);
          return null;
        })
        .then((prompt) => {
          if (abort.signal.aborted) return;
          setUnfitted(prompt ? null : refusal);
          setDraft((d) => d && ({ ...d, fits: used, ...(prompt ? { prompt } : {}) }));
        });
    }, REFIT_WAIT_MS);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [fitting, picking, used, draftModel, written, offered.continueVideo]);

  // Focus goes to what replaces the control that vanished.
  useEffect(() => {
    if (handBack.current === "edit") editRef.current?.focus();
    else if (handBack.current === "root") rootRef.current?.focus();
    handBack.current = null;
  }, [editing, writing, starting]);
  // A made video's Edit opens under it: brought into view, the keyboard on it.
  const isTake = !!take;
  useEffect(() => {
    if (!isTake) return;
    rootRef.current?.focus({ preventScroll: true });
    rootRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }, [isTake]);

  const press = (d: Draft) => {
    if (!actions) return;
    const refs = takenOf(d);
    const override: VideoCardOverride = {
      model: d.model, aspect: d.choice.aspect, durationS: d.choice.duration, resolution: d.choice.resolution, sound: d.choice.sound,
      startFrame: refs.start ?? null, endFrame: refs.end ?? null,
      referencePhotos: refs.photos, referenceVideos: refs.videos, referenceAudios: refs.audios,
      prompt: d.prompt, promptAsIs: d.asIs !== false,
    };
    setSent({ prompt: d.prompt, model: d.model, choice: d.choice, refs: d.refs, asIs: d.asIs });
    setDraft(null);
    setWriting(false);
    setUnfitted(null);
    handBack.current = "root";
    void start({ video: withRefs(offered, refs), sessionId: actions.sessionId, offerId: card.offerId ?? null, override, newCard: !!take });
  };

  // The model refused a real person: the same prompt with the model that takes one and everything the clip carries
  // (HappyWan for photos, clips and a voice), its nearest settings. None where no model does: a clip without the logo
  // is not the one asked for.
  const peopleModel = reason === "real_person_refused" ? peopleVideoModel(catalogue) : null;
  const people = reason === "real_person_refused"
    ? peopleVideoModel(catalogue, { photos: video.referencePhotos?.length, videos: video.referenceVideos.length, audios: used.audios.length }) : null;
  const peopleDraft: Draft | null = people ? { ...shown, model: people.id, choice: choiceFor(people, shown.choice) } : null;
  const peoplePrice = peopleDraft ? priceOf(peopleDraft) : null;
  // A character element's photo in it: one click starts the video ON that photo with the people model —
  // the photo its start frame, no reference photos, the user's own words written again (not the checked prompt as it is).
  const character = video.elementMap?.find((e) => e.category === "character" && e.photos.length > 0);
  const characterPhoto = character ? video.referencePhotos[character.photos[0] - 1] ?? null : null;
  const peopleFrame = peopleModel && !people && characterPhoto && !video.startFrame && !used.audios.length
    && peopleModel.frames.includes("first_frame") ? peopleModel : null;
  const frameDraft: Draft | null = peopleFrame && characterPhoto ? {
    prompt: offered.prompt, asIs: false, model: peopleFrame.id, choice: choiceFor(peopleFrame, shown.choice),
    refs: { start: characterPhoto, end: null, photos: [], videos: [], audios: [], elements: [] },
  } : null;
  const peopleFramePrice = frameDraft ? priceOf(frameDraft) : null;

  // Why an element's files are not in it — said for the card's own set (another one: the lines below).
  const leftOutLines = unchanged ? videoLeftOutLines(video.leftOut, { modelId: shown.model, side: video.endFrame && !video.startFrame ? "end" : "start", catalogue, intl }) : [];
  // The clip it was to follow is off: said before Generate, for the result is another thing.
  const followsClip = (refs: OfferRefs) => refTiles(refs, offered.continueVideo?.id).some((t) => !t.element && t.videos.length > 0);
  const noCopy = canStart && followsClip(base.refs) && !followsClip(used);
  // What the model picked can't take: its tiles are faded, the reason said.
  const takesNone = !!model && left.photos + left.videos + left.audios > 1 && !used.photos.length && !used.videos.length && !used.audios.length;
  const leftLines = model && canStart ? [
    ...(left.end ? [formatMessage({ id: "ai_video.end_photo_left_out", defaultMessage: "{model} takes no end photo, so it is left out." }, { model: model.label })] : []),
    ...(takesNone ? [formatMessage(
      { id: "ai_video.confirm.takes_none", defaultMessage: "{model} can't use these references, so they are left out." }, { model: model.label },
    )] : [
    ...(left.videos && left.tooLong ? [formatMessage(
      { id: "ai_video.confirm.videos_too_long", defaultMessage: "{model} follows up to {max} s of video, so what doesn't fit is left out." },
      { model: model.label, max: model.max_reference_seconds },
    )] : left.videos && !noCopy ? [formatMessage(
      { id: "ai_video.retired_videos_left_out", defaultMessage: "{model} takes {max, plural, =0 {no reference videos} one {at most # reference video} other {at most # reference videos}}, so {count, plural, one {# is} other {# are}} left out." },
      { model: model.label, max: used.videos.length, count: left.videos },
    )] : []),
    ...(left.photos ? [formatMessage(
      { id: "ai_video.retired_photos_left_out", defaultMessage: "{model} takes {max, plural, =0 {no reference photos} one {at most # reference photo} other {at most # reference photos}}, so {count, plural, one {# is} other {# are}} left out." },
      { model: model.label, max: used.photos.length, count: left.photos },
    )] : []),
    ...(left.audios ? [formatMessage(
      { id: "ai_video.retired_audios_left_out", defaultMessage: "{model} follows {max, plural, =0 {no audio} one {at most # audio file} other {at most # audio files}}, so {count, plural, one {# is} other {# are}} left out." },
      { model: model.label, max: used.audios.length, count: left.audios },
    )] : []),
    ]),
  ] : [];
  const notes = [...(take?.notes ?? []), ...(retired && !sent && !running ? retired.notes : []), ...leftOutLines, ...leftLines];

  const trimmed = shown.prompt.trim();
  const shortHint = (cost: number | null) => creditShortHint(intl, cost, balance);

  const title = take ? take.title : running
    ? formatMessage({ id: "ai_video.confirm.making", defaultMessage: "Generating" })
    : reason
      ? formatMessage({ id: "ai_video.confirm.not_made", defaultMessage: "Not generated" })
      : formatMessage({ id: "ai_video.confirm.ready", defaultMessage: "Ready to generate" });
  const settingsValue: AiVideoComposerValue = { model: shown.model, choice: shown.choice, references: referencePicks(used.videos) };
  const promptId = `video-confirm-prompt-${card.offerId ?? "take"}`;
  const promptLabel = formatMessage({ id: "ai_video.confirm.prompt_label", defaultMessage: "Prompt" });

  return (
    <section
      ref={rootRef}
      tabIndex={-1}
      data-testid="action-video-offer"
      data-confirm="true"
      data-take={take ? true : undefined}
      data-status={running ? "running" : reason ? "failed" : editing ? "editing" : "offer"}
      aria-label={title}
      className={cn("my-1.5 w-full rounded-xl border border-line2 bg-panel shadow-card outline-none scroll-mb-44", !running && "max-w-[88%]")}
    >
      <header className="flex items-center gap-2 border-b border-line2 px-4 py-2.5">
        <Clapperboard className="size-4 shrink-0 text-faint" aria-hidden />
        <span className="min-w-0 truncate text-sm font-medium text-ink">{title}</span>
        {/* One part's price read as the whole video's. */}
        {offered.series && offered.series.of > 1 && (
          <span className="shrink-0 text-sm text-dim" data-testid="video-confirm-part">
            {formatMessage({ id: "ai_video.confirm.part", defaultMessage: "Part {part} of {of}" }, { part: offered.series.part, of: offered.series.of })}
          </span>
        )}
        <span className="ml-auto shrink-0 text-xs text-faint" data-testid="video-offer-where">{where}</span>
      </header>

      <div className="flex flex-col gap-3 border-b border-line2 bg-card px-4 py-3">
        <VideoOfferReferences
          refs={shown.refs} used={used} onChange={(refs) => change({ refs })} model={model} continued={offered.continueVideo ?? null}
          editable={canStart} disabled={disabled || starting} onPicking={setPicking}
        />
        <div>
          {writing ? (
            <>
              <h3 className="mb-1.5 text-xs text-dim"><label htmlFor={promptId}>{promptLabel}</label></h3>
              <Textarea
                id={promptId}
                data-testid="video-confirm-prompt-input"
                autoFocus
                rows={6}
                maxLength={model?.prompt_max ?? catalogue?.prompt_max ?? 2000}
                value={shown.prompt}
                readOnly={fitting}
                aria-busy={fitting}
                onChange={(e) => setDraft(editOf({ ...shown, prompt: e.target.value, asIs: true }))}
                className="field-sizing-content min-h-32 max-h-80 bg-panel px-3 py-2.5 text-[15px] leading-relaxed read-only:text-dim md:text-[15px]"
              />
            </>
          ) : (
            <PromptText prompt={shown.prompt} label={promptLabel} dim={fitting} onWrite={canStart && !disabled ? write : undefined} />
          )}
          <p className="mt-1.5 flex items-center gap-1.5 text-xs text-dim empty:hidden" role="status" data-testid="video-confirm-fitting">
            {fitting && !picking ? (
              <>
                <Loader2 className="size-3.5 animate-spin" aria-hidden />
                {formatMessage({ id: "ai_video.confirm.fitting", defaultMessage: "Updating the prompt to match the references" })}
              </>
            ) : unfitted ? aiVideoFailureText(unfitted, intl, { model: shown.model, catalogue })
              : unfitted === "" ? formatMessage({ id: "ai_video.confirm.unfitted", defaultMessage: "The prompt wasn't updated. Edit it to match the references." }) : null}
          </p>
        </div>
      </div>

      <div className="flex flex-col gap-3 px-4 py-3">
        <div
          className="flex flex-wrap items-center gap-1.5" data-testid="video-confirm-settings" role="group"
          aria-label={formatMessage({ id: "ai_video.confirm.settings", defaultMessage: "Settings" })}
        >
          {[modelLabel, ...videoSpecParts({ model: shown.model, durationS: shown.choice.duration, aspect: shown.choice.aspect, resolution: shown.choice.resolution, sound: shown.choice.sound }, catalogue, intl, { full: true })]
            .map((part, index) => { // keyed by place: a changed setting keeps its button, so the closed window hands focus back to it
              const mark = index === 0 && model ? <VideoModelMark model={model} className="size-3.5 shrink-0" /> : null;
              return canStart ? (
                <button
                  key={index} type="button" className={cn(CHIP, CHIP_BUTTON)} disabled={disabled} aria-haspopup="dialog"
                  data-testid={index === 0 ? "video-confirm-model" : "video-confirm-setting"}
                  onClick={() => { setSettingsMounted(true); setSettingsOpen(true); }}
                >
                  {mark}<span className="truncate">{part}</span><ChevronDown className="size-3 shrink-0 text-dim" aria-hidden />
                </button>
              ) : <span key={index} className={CHIP}>{mark}<span className="truncate">{part}</span></span>;
            })}
        </div>

        {noCopy && (
          <p className="text-xs text-ink" role="status" data-testid="video-confirm-not-a-copy">
            {formatMessage({ id: "ai_video.confirm.not_a_copy", defaultMessage: "Without the reference video this is no longer a copy: a new video is made from the prompt." })}
          </p>
        )}
        {canStart && clipsAdd > 0 && withoutClips !== null && (
          <p className="text-xs text-dim" data-testid="video-confirm-clip-price">
            {formatMessage(
              { id: "ai_video.references_add", defaultMessage: "{count, plural, one {The reference video adds} other {The reference videos add}} {credits, plural, one {# credit} other {# credits}}." },
              { count: used.videos.length, credits: clipsAdd },
            )}{" "}
            {formatMessage(
              { id: "ai_video.confirm.from_prompt_alone", defaultMessage: "From the prompt alone it's up to {credits, plural, one {# credit} other {# credits}}, but it won't follow the original." },
              { credits: withoutClips },
            )}
          </p>
        )}
        {notes.map((line) => (
          <p key={line} className="text-xs text-dim" data-testid="video-confirm-left-out">{line}</p>
        ))}

        {running && generation ? (
          <VideoProgress status={generation.status} startedAt={startedAt} testId="video-offer-running" photoUrl={video.startFrame?.url} {...videoMakingProps(video, generation, catalogue)} />
        ) : null}

        <div aria-live="polite" className="text-xs empty:hidden">
          {reason ? (
            <p className="text-destructive" data-testid="video-offer-failed">{aiVideoFailureText(reason, intl, { model: (refusedCode ? null : generation?.model) ?? shown.model, catalogue, ...cardLimits(run, generation) })}</p>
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
            ) : peopleFrame && frameDraft && peopleFramePrice !== null && !editing ? (
              <Hint content={shortHint(peopleFramePrice)}>
                <Button type="button" size="sm" variant="accent" data-testid="video-offer-people-frame" disabled={disabled || starting || (typeof balance === "number" && balance < peopleFramePrice)} onClick={() => press(frameDraft)}>
                  {starting ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Clapperboard className="size-3.5" aria-hidden />}
                  {videoStartOnPhotoLabel(peopleFrame.label, peopleFramePrice, intl)}
                </Button>
              </Hint>
            ) : (editing || offerAgain || starting) && (
              <Hint content={trialRefuses ? undefined : shortHint(price)}>
              <Button
                type="button" size="sm" variant={reason && !editing ? "outline" : "accent"} data-testid="video-offer-generate"
                disabled={disabled || starting || short || trialRefuses || price === null || !trimmed || fitting}
                onClick={() => press({ ...shown, prompt: trimmed })}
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
            {writing ? (
              <Button
                type="button" size="sm" variant="outline" data-testid="video-confirm-done" disabled={disabled || starting}
                onClick={() => { setWriting(false); handBack.current = "edit"; }}
              >
                <Check className="size-3.5" aria-hidden />
                {formatMessage({ id: "ai_video.done", defaultMessage: "Done" })}
              </Button>
            ) : (
              <Button ref={editRef} type="button" size="sm" variant="outline" data-testid="video-confirm-edit" disabled={disabled || starting} onClick={write}>
                <Pencil className="size-3.5" aria-hidden />
                {formatMessage({ id: "ai_video.confirm.edit_prompt", defaultMessage: "Edit prompt" })}
              </Button>
            )}
            {(editing || take) && (
              <Button type="button" size="sm" variant="ghost" data-testid="video-confirm-cancel" disabled={starting} onClick={cancel}>
                {formatMessage({ id: "ai_video.confirm.cancel", defaultMessage: "Cancel" })}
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
          hasPhotos={!!used.start}
          description={formatMessage({ id: "ai_video.confirm.settings_description", defaultMessage: "Change what this video is made with. Done brings you back to the prompt." })}
          onChange={(next) => {
            if (next.model !== shown.model || !sameChoice(next.choice, shown.choice)) change({ model: next.model, choice: next.choice });
          }}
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
function PromptText({ prompt, label, dim, onWrite }: { prompt: string; label: string; dim: boolean; onWrite?: () => void }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <h3 className="text-xs text-dim">{label}</h3>
      {/* A click writes in it; the keyboard has Edit prompt. Words selected to copy are not a click. */}
      <p
        tabIndex={0}
        aria-label={label}
        data-testid="video-offer-prompt"
        onClick={onWrite && (() => { if (!window.getSelection()?.toString()) onWrite(); })}
        className={cn(
          "max-h-80 overflow-y-auto whitespace-pre-wrap text-[15px] leading-relaxed text-ink [overflow-wrap:anywhere] outline-none focus-visible:ring-2 focus-visible:ring-ring",
          onWrite && "-mx-2 cursor-text rounded-md px-2 transition-colors hover:bg-muted", dim && "text-dim",
        )}
      >
        {prompt}
      </p>
    </div>
  );
}

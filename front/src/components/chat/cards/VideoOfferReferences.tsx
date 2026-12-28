"use client";

import { Loader2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { ElementsGallery } from "@/components/elements/ElementsGallery";
import { ElementsIcon } from "@/components/layout/app-nav";
import { assetAudio, audioSeconds, referenceAudioRefusal } from "@/components/media/aiVideoText";
import { AudioTileFace, AudioTilePlay } from "@/components/media/audio";
import { referencePickRefusal } from "@/components/media/mediaAiEdit";
import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog";
import { AttachMenu, Captioned, THUMB, THUMB_REMOVE } from "@/components/media/promptBar";
import { MediaViewerDialog, type ViewerItem } from "@/components/media/MediaViewer";
import { ReferenceFace } from "@/components/media/ReferenceFace";
import type { AiVideoReference } from "@/components/media/useAiVideoForm";
import { useElements } from "@/hooks/useElements";
import { fileChangedText } from "@/lib/apiErrorText";
import { ALLOWED_IMAGE_TYPES, ALLOWED_VIDEO_TYPES, MODEL_AUDIO_TYPES } from "@/lib/mediaTypes";
import { cn } from "@/lib/utils";
import type { AiVideoModel } from "@/services/aiVideos";
import { uploadLibraryFile, type MediaAsset } from "@/services/mediaLibrary";
import type { Element } from "@/types/elements";
import type { ChatVideoCard } from "@/types/session";

import { addElement, dropTiles, refTiles, type OfferRefs, type OfferRefTile } from "./videoOfferRefs";

/**
 * What a checked offer is made from ("…"):
 * the clip it follows, its photos, elements and voices, each
 * a tile that opens large (a sound plays in place), with its × while the card can start, and one "+" — the device,
 * Media, the user's elements. A character comes with its own voice, as a video naming it does. `onPicking`: a menu or
 * window of it is open, so the prompt waits for the choice.
 */
export function VideoOfferReferences({ refs, used, onChange, model, continued, editable, disabled, onPicking }: {
  refs: OfferRefs;
  /** Those the model takes: the rest are shown faded (a line under the settings says why). */
  used: OfferRefs;
  onChange: (refs: OfferRefs) => void;
  model: AiVideoModel | null;
  /** The clip a continuation carries on: shown first, never taken off here. */
  continued: ChatVideoCard["continueVideo"];
  /** The card can start: its files come off and new ones go in; else they are only shown. */
  editable: boolean;
  disabled: boolean;
  onPicking: (open: boolean) => void;
}) {
  const intl = useIntl();
  const fileRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState<"elements" | "library" | null>(null);
  const [uploading, setUploading] = useState<{ key: string; name: string }[]>([]);
  const elements = useElements();
  const tiles = refTiles(refs, continued?.id);
  const usedKeys = new Set(refTiles(used, continued?.id).map((t) => t.key));
  // A clip that starts or ends on a photo takes no references: none is offered until that photo is off.
  const adds = editable && !!model && !refs.start && !refs.end
    && (model.takes_reference_photos || model.takes_reference_audio || model.takes_reference_video);
  const [viewing, setViewing] = useState<string | null>(null);
  const groupRef = useRef<HTMLDivElement>(null);
  // The × that went away with its tile hands focus to the "+", or to the row.
  const handOn = useRef(false);
  useEffect(() => {
    if (!handOn.current) return;
    handOn.current = false;
    (groupRef.current?.querySelector<HTMLElement>('[data-testid="video-confirm-reference-add"]') ?? groupRef.current)?.focus();
  }, [refs]);
  // An upload ends after other changes: each change is made on the references as they are then.
  const latest = useRef(refs);
  useEffect(() => { latest.current = refs; }, [refs]);
  const set = (next: OfferRefs) => { latest.current = next; onChange(next); };
  const drop = (key: string) => set(dropTiles(latest.current, refTiles(latest.current).filter((t) => t.key === key)));
  const show = (next: typeof open) => { setOpen(next); onPicking(next !== null); };

  const tooMany = (dropped: number) => model && toast.warning(intl.formatMessage(
    { id: "ai_video.attach_too_many", defaultMessage: "{dropped, plural, one {# file wasn't added} other {# files weren't added}}: {model} takes no more." },
    { dropped, model: model.label },
  ));

  const toggle = (item: Element): boolean => {
    const tile = tiles.find((t) => t.element?.slug === item.slug);
    if (tile) {
      drop(tile.key);
      return true;
    }
    if (!model) return false;
    const own = addElement(latest.current, item, model);
    if (!own.added) {
      if (own.left) tooMany(own.left);
      else toast.warning(intl.formatMessage(
        { id: "ai_video.confirm.element_no_files", defaultMessage: "{name} has no photo or audio a video can use yet." }, { name: item.name },
      ));
      return false;
    }
    const voice = item.voice ? elements.items.find((e) => e.id === item.voice?.id) : undefined;
    const both = voice ? addElement(own.refs, voice, model) : own;
    if (own.left) tooMany(own.left);
    set(both.refs);
    return true;
  };

  /** A file of the user's own, from Media: refused in the same words as the Generate video window. */
  const refuse = (now: OfferRefs, picked: MediaAsset[], next: MediaAsset): string | null => {
    if (!model) return null;
    const many = intl.formatMessage(
      { id: "ai_video.attach_too_many", defaultMessage: "{dropped, plural, one {# file wasn't added} other {# files weren't added}}: {model} takes no more." },
      { dropped: 1, model: model.label },
    );
    const same = picked.filter((a) => a.media_type === next.media_type);
    const kind = next.media_type === "video" ? "video" : next.media_type === "audio" ? "audio" : "photo";
    if (kind === "video" ? !model.takes_reference_video : kind === "audio" ? !model.takes_reference_audio : !model.takes_reference_photos)
      return intl.formatMessage(
        { id: "ai_video.attach_kind_refused", defaultMessage: "{model} can't use {kind, select, video {a video} audio {audio} other {a photo}} here." },
        { model: model.label, kind },
      );
    if (kind === "video") {
      const held: AiVideoReference[] = now.videos.map((v) => ({ id: v.id, url: v.url ?? null, seconds: v.seconds }));
      return held.length + same.length >= model.max_reference_videos ? many : referencePickRefusal(next, model, intl, held, same);
    }
    if (kind === "audio") {
      if (now.audios.length + same.length >= model.max_reference_audios) return many;
      const held = audioSeconds(now.audios) + same.reduce((total, a) => total + (a.duration_seconds ?? 0), 0);
      return referenceAudioRefusal(next, intl, held, now.audios.map((a) => a.id), model);
    }
    return now.photos.length + same.length >= model.max_reference_photos ? many : null;
  };

  const addAssets = (assets: MediaAsset[]) => {
    for (const asset of assets) {
      const now = latest.current;
      const refusal = refuse(now, [], asset);
      if (refusal) {
        toast.warning(refusal);
      } else if (asset.media_type === "video") {
        set({ ...now, videos: [...now.videos, { kind: "library", id: asset.id, seconds: asset.duration_seconds ?? null, url: asset.url }] });
      } else if (asset.media_type === "audio") {
        const { id, name, seconds } = assetAudio(asset);
        set({ ...now, audios: [...now.audios, { kind: "library", id, name, seconds, url: asset.url }] });
      } else if (!now.photos.some((p) => p.id === asset.id)) {
        set({ ...now, photos: [...now.photos, { kind: "library", id: asset.id, n: null, url: asset.url }] });
      }
    }
  };

  /** A device file goes into Media first: a reference is a file the server keeps. */
  const upload = async (file: File) => {
    const key = crypto.randomUUID();
    setUploading((now) => [...now, { key, name: file.name }]);
    try {
      addAssets([await uploadLibraryFile(file)]);
    } catch (error) {
      toast.error(fileChangedText(error, intl) ?? intl.formatMessage({ id: "media_library.upload_failed", defaultMessage: "Couldn't upload that file" }));
    } finally {
      setUploading((now) => now.filter((u) => u.key !== key));
    }
  };

  const nameOf = (tile: OfferRefTile) => {
    if (tile.element) return tile.element.name;
    if (tile.frame) {
      const [frame] = tile.photos;
      const photo = frame?.n
        ? intl.formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: frame.n })
        : intl.formatMessage({ id: "chat.attach.photo", defaultMessage: "Photo" });
      return tile.frame === "start"
        ? intl.formatMessage({ id: "ai_video.chat.starts_from", defaultMessage: "Starts from {photo}" }, { photo })
        : intl.formatMessage({ id: "ai_video.chat.ends_on", defaultMessage: "Ends on {photo}" }, { photo });
    }
    if (tile.audios[0]) return tile.audios[0].n
      ? intl.formatMessage({ id: "ai_video.confirm.audio_n", defaultMessage: "Audio {n}" }, { n: tile.audios[0].n })
      : tile.audios[0].name ?? intl.formatMessage({ id: "ai_video.reference_audio_tile", defaultMessage: "Audio" });
    if (tile.videos[0]?.n) return intl.formatMessage({ id: "ai_video.chat.video_n", defaultMessage: "Video {n}" }, { n: tile.videos[0].n });
    if (tile.videos[0]) return intl.formatMessage({ id: "ai_video.reference_tile", defaultMessage: "Reference video" });
    return tile.photos[0]?.n
      ? intl.formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: tile.photos[0].n })
      : intl.formatMessage({ id: "chat.attach.photo", defaultMessage: "Photo" });
  };
  const label = intl.formatMessage({ id: "ai_video.confirm.references_label", defaultMessage: "References" });
  const accept = [
    ...(model?.takes_reference_photos ? ALLOWED_IMAGE_TYPES : []), ...(model?.takes_reference_video ? ALLOWED_VIDEO_TYPES : []),
    ...(model?.takes_reference_audio ? MODEL_AUDIO_TYPES : []),
  ];
  const chosen = elements.items.filter((item) => refs.elements.some((e) => e.slug === item.slug)).map((item) => item.id);

  const continuedName = continued?.n
    ? intl.formatMessage({ id: "ai_video.confirm.continues", defaultMessage: "Continues Video {n}" }, { n: continued.n })
    : intl.formatMessage({ id: "ai_video.confirm.continues_clip", defaultMessage: "Continues a video" });
  // Every photo and clip of the row, in its order: a tile opens on its own first one, the arrows go on to the rest.
  const files: ViewerItem[] = [
    ...(continued?.url ? [{ key: "continued", url: continued.url, video: true, alt: continuedName }] : []),
    ...tiles.flatMap((tile) => [
      ...tile.photos.flatMap((f) => (f.url ? [{ key: `${tile.key}/${f.id}`, url: f.url, alt: nameOf(tile) }] : [])),
      ...tile.videos.flatMap((f) => (f.url ? [{ key: `${tile.key}/${f.id}`, url: f.url, video: true, alt: nameOf(tile) }] : [])),
    ]),
  ];
  const shownAt = files.findIndex((f) => f.key === viewing);
  const opener = (key: string | undefined, name: string) => key && (
    <button
      type="button" className="absolute inset-0 cursor-zoom-in rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring" data-testid="video-confirm-reference-open"
      aria-label={intl.formatMessage({ id: "shared_chat.open_media", defaultMessage: "Open {name}" }, { name })}
      onClick={() => setViewing(key)}
    />
  );
  if (!tiles.length && !continued && !adds && !uploading.length) return null;

  return (
    <div data-testid="video-confirm-references-row">
      <h3 className="mb-1.5 text-xs text-dim">{label}</h3>
      <div ref={groupRef} tabIndex={-1} className="flex flex-wrap items-start gap-2.5 outline-none" role="group" aria-label={label}>
        {continued && (
          <Captioned caption={continuedName}>
            <span className={THUMB} data-testid="video-confirm-continues">
              <ReferenceFace reference={{ id: continued.id, url: continued.url ?? null, seconds: null }} caption={continuedName} still />
              {opener(continued.url ? "continued" : undefined, continuedName)}
            </span>
          </Captioned>
        )}
        {tiles.map((tile) => {
          const name = nameOf(tile);
          const count = tile.photos.length + tile.videos.length;
          return (
            <Captioned key={tile.key} caption={name}>
              <span className={THUMB} data-testid="video-confirm-reference" data-key={tile.key} data-used={usedKeys.has(tile.key)}>
                <TileFace tile={tile} name={name} elements={elements.items} faded={!usedKeys.has(tile.key)} />
                {opener(files.find((f) => f.key.startsWith(`${tile.key}/`))?.key, name)}
                {count > 1 && (
                  <span className="pointer-events-none absolute bottom-1 left-1 rounded-[4px] bg-background/90 px-1 font-mono text-[10px] leading-4 text-ink" aria-hidden>{count}</span>
                )}
                {editable && (
                  <button
                    type="button" disabled={disabled} className={cn(THUMB_REMOVE, "opacity-100")} data-testid="video-confirm-reference-remove"
                    aria-label={intl.formatMessage({ id: "ai_video.photo_remove", defaultMessage: "Remove {photo}" }, { photo: name })}
                    onClick={() => { handOn.current = true; drop(tile.key); }}
                  >
                    <X className="size-3" aria-hidden />
                  </button>
                )}
              </span>
            </Captioned>
          );
        })}
        {uploading.map((file) => (
          <Captioned key={file.key} caption={file.name}>
            <span className={THUMB} role="progressbar" aria-label={intl.formatMessage({ id: "ai_video.file_uploading", defaultMessage: "Uploading {name}" }, { name: file.name })}>
              <span className="absolute inset-0 flex items-center justify-center"><Loader2 className="size-4 animate-spin text-ink" aria-hidden /></span>
            </span>
          </Captioned>
        ))}
        {adds && <Captioned caption={intl.formatMessage({ id: "ai_video.attach_caption", defaultMessage: "Add" })}>
          <AttachMenu
            label={intl.formatMessage({ id: "ai_video.confirm.reference_add", defaultMessage: "Add a reference" })}
            disabled={disabled}
            onDevice={() => fileRef.current?.click()}
            onLibrary={() => show("library")}
            extra={[{
              key: "elements", icon: <ElementsIcon />, onSelect: () => show("elements"), testId: "video-confirm-reference-elements",
              label: intl.formatMessage({ id: "ai_video.confirm.reference_elements", defaultMessage: "Elements: characters, places, voices" }),
            }]}
            testIds={{ trigger: "video-confirm-reference-add", device: "video-confirm-reference-device", library: "video-confirm-reference-library" }}
          />
        </Captioned>}
      </div>
      <input
        ref={fileRef} type="file" multiple hidden accept={accept.join(",")} data-testid="video-confirm-reference-input" tabIndex={-1} aria-hidden
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          files.forEach((file) => void upload(file));
        }}
      />
      <ElementsGallery
        open={open === "elements"} onOpenChange={(next) => show(next ? "elements" : null)}
        items={elements.items} isLoading={elements.isLoading} failed={elements.failed} onRetry={() => void elements.refresh()}
        chosenIds={chosen} onToggle={toggle} forVideo
      />
      {open === "library" && (
        <MediaLibraryDialog
          open onOpenChange={(next) => show(next ? "library" : null)} maxSelect={10} allowVideoPick
          refusePick={(picked, next) => refuse(refs, picked, next)} onPicked={addAssets}
        />
      )}
      <MediaViewerDialog
        open={shownAt >= 0} onOpenChange={(next) => { if (!next) setViewing(null); }}
        title={files[shownAt]?.alt ?? label} description={label} items={files} index={Math.max(shownAt, 0)}
        onIndexChange={(at) => setViewing(files[at]?.key ?? null)} autoPlay
      />
    </div>
  );
}

/** A tile's face: its first photo, its sound (played here), or its clip's first frame. Faded alone: its buttons still work. */
function TileFace({ tile, name, elements, faded }: { tile: OfferRefTile; name: string; elements: Element[]; faded: boolean }) {
  const fade = faded ? "opacity-40" : undefined;
  const [photo] = tile.photos;
  if (photo) {
    // eslint-disable-next-line @next/next/no-img-element -- a stored photo, shown as it is
    return photo.url ? <img src={photo.url} alt={name} className={cn("size-full object-cover", fade)} /> : <span className="sr-only">{name}</span>;
  }
  const [audio] = tile.audios;
  if (audio) {
    const url = audio.url ?? elements.flatMap((e) => e.images).find((f) => f.assetId === audio.id)?.url;
    return (
      <>
        <AudioTileFace name={name} durationSeconds={audio.seconds} size="strip" className={fade} />
        {url && (
          <span className="pointer-events-none absolute left-1 top-1">
            <AudioTilePlay src={url} name={name} durationSeconds={audio.seconds} className="pointer-events-auto" />
          </span>
        )}
      </>
    );
  }
  const [video] = tile.videos;
  return video ? <span className={cn("absolute inset-0", fade)}><ReferenceFace reference={{ id: video.id, url: video.url ?? null, seconds: video.seconds }} caption={name} still /></span> : null;
}

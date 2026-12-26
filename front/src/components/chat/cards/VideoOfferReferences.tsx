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
import { ReferenceFace } from "@/components/media/ReferenceFace";
import type { AiVideoReference } from "@/components/media/useAiVideoForm";
import { useElements } from "@/hooks/useElements";
import { fileChangedText } from "@/lib/apiErrorText";
import { ALLOWED_IMAGE_TYPES, ALLOWED_VIDEO_TYPES, MODEL_AUDIO_TYPES } from "@/lib/mediaTypes";
import { cn } from "@/lib/utils";
import type { AiVideoModel } from "@/services/aiVideos";
import { uploadLibraryFile, type MediaAsset } from "@/services/mediaLibrary";
import type { Element } from "@/types/elements";

import { addElement, dropTiles, refTiles, type OfferRefs, type OfferRefTile } from "./videoOfferRefs";

/**
 * A checked offer's references in its Edit ("…"):
 * each element or file a tile with its ×, and one "+" — the device, Media, the
 * user's elements. A character comes with its own voice, as a video naming it does. `onPicking`: a menu or window of
 * it is open, so the prompt waits for the choice.
 */
export function VideoOfferReferences({ refs, onChange, model, continued, disabled, onPicking }: {
  refs: OfferRefs;
  onChange: (refs: OfferRefs) => void;
  model: AiVideoModel;
  /** The clip a continuation carries on: never taken off here. */
  continued: string | null;
  disabled: boolean;
  onPicking: (open: boolean) => void;
}) {
  const intl = useIntl();
  const fileRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState<"elements" | "library" | null>(null);
  const [uploading, setUploading] = useState<{ key: string; name: string }[]>([]);
  const elements = useElements();
  const tiles = refTiles(refs, continued);
  // An upload ends after other changes: each change is made on the references as they are then.
  const latest = useRef(refs);
  useEffect(() => { latest.current = refs; }, [refs]);
  const set = (next: OfferRefs) => { latest.current = next; onChange(next); };
  const drop = (key: string) => set(dropTiles(latest.current, refTiles(latest.current).filter((t) => t.key === key)));
  const show = (next: typeof open) => { setOpen(next); onPicking(next !== null); };

  const tooMany = (dropped: number) => toast.warning(intl.formatMessage(
    { id: "ai_video.attach_too_many", defaultMessage: "{dropped, plural, one {# file wasn't added} other {# files weren't added}}: {model} takes no more." },
    { dropped, model: model.label },
  ));

  const toggle = (item: Element): boolean => {
    const tile = tiles.find((t) => t.element?.slug === item.slug);
    if (tile) {
      drop(tile.key);
      return true;
    }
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
      const held: AiVideoReference[] = now.videos.map((v) => ({ id: v.id, url: null, seconds: v.seconds }));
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
        set({ ...now, videos: [...now.videos, { kind: "library", id: asset.id, seconds: asset.duration_seconds ?? null }] });
      } else if (asset.media_type === "audio") {
        const { id, name, seconds } = assetAudio(asset);
        set({ ...now, audios: [...now.audios, { kind: "library", id, name, seconds }] });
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
    if (tile.audios[0]) return tile.audios[0].n
      ? intl.formatMessage({ id: "ai_video.confirm.audio_n", defaultMessage: "Audio {n}" }, { n: tile.audios[0].n })
      : tile.audios[0].name ?? intl.formatMessage({ id: "ai_video.reference_audio_tile", defaultMessage: "Audio" });
    if (tile.videos[0]) return intl.formatMessage({ id: "ai_video.reference_tile", defaultMessage: "Reference video" });
    return tile.photos[0]?.n
      ? intl.formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: tile.photos[0].n })
      : intl.formatMessage({ id: "chat.attach.photo", defaultMessage: "Photo" });
  };
  const label = intl.formatMessage({ id: "ai_video.confirm.references_label", defaultMessage: "References" });
  const accept = [
    ...(model.takes_reference_photos ? ALLOWED_IMAGE_TYPES : []), ...(model.takes_reference_video ? ALLOWED_VIDEO_TYPES : []),
    ...(model.takes_reference_audio ? MODEL_AUDIO_TYPES : []),
  ];
  const chosen = elements.items.filter((item) => refs.elements.some((e) => e.slug === item.slug)).map((item) => item.id);

  return (
    <div data-testid="video-confirm-references-edit">
      <h3 className="mb-1.5 text-xs text-dim">{label}</h3>
      <div className="flex flex-wrap items-start gap-2.5" role="group" aria-label={label}>
        {tiles.map((tile) => {
          const name = nameOf(tile);
          const count = tile.photos.length + tile.videos.length;
          return (
            <Captioned key={tile.key} caption={name}>
              <span className={THUMB} data-testid="video-confirm-reference" data-key={tile.key}>
                <TileFace tile={tile} name={name} elements={elements.items} />
                {count > 1 && (
                  <span className="pointer-events-none absolute bottom-1 left-1 rounded-[4px] bg-background/90 px-1 font-mono text-[10px] leading-4 text-ink" aria-hidden>{count}</span>
                )}
                <button
                  type="button" disabled={disabled} className={cn(THUMB_REMOVE, "opacity-100")} data-testid="video-confirm-reference-remove"
                  aria-label={intl.formatMessage({ id: "ai_video.photo_remove", defaultMessage: "Remove {photo}" }, { photo: name })}
                  onClick={() => drop(tile.key)}
                >
                  <X className="size-3" aria-hidden />
                </button>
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
        <Captioned caption={intl.formatMessage({ id: "ai_video.attach_caption", defaultMessage: "Add" })}>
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
        </Captioned>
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
    </div>
  );
}

/** A tile's face: its first photo, its sound (played here when an element holds its file), or a clip. */
function TileFace({ tile, name, elements }: { tile: OfferRefTile; name: string; elements: Element[] }) {
  const [photo] = tile.photos;
  if (photo) {
    // eslint-disable-next-line @next/next/no-img-element -- a stored photo, shown as it is
    return photo.url ? <img src={photo.url} alt={name} className="size-full object-cover" /> : <span className="sr-only">{name}</span>;
  }
  const [audio] = tile.audios;
  if (audio) {
    const url = elements.flatMap((e) => e.images).find((f) => f.assetId === audio.id)?.url;
    return (
      <>
        <AudioTileFace name={name} durationSeconds={audio.seconds} size="strip" />
        {url && (
          <span className="pointer-events-none absolute inset-0 grid place-items-center pb-5">
            <AudioTilePlay src={url} name={name} durationSeconds={audio.seconds} className="pointer-events-auto" />
          </span>
        )}
      </>
    );
  }
  const [video] = tile.videos;
  return video ? <ReferenceFace reference={{ id: video.id, url: null, seconds: video.seconds }} caption={name} /> : null;
}

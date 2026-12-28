import { referenceAudioSeconds } from "@/components/media/aiVideoText";
import { SECONDS_SLACK } from "@/components/media/mediaAiEdit";
import type { AiVideoModel } from "@/services/aiVideos";
import type { Element } from "@/types/elements";
import type { ChatVideoCard, ChatVideoElement, ChatVideoFrame } from "@/types/session";

/**
 * What a checked offer is made from while the user changes it ("…"):
 * the files in the order they are sent and who is who among them (1-based places, as the server's map).
 */
export interface OfferRefs {
  photos: ChatVideoFrame[];
  videos: ChatVideoCard["referenceVideos"];
  audios: NonNullable<ChatVideoCard["referenceAudios"]>;
  elements: ChatVideoElement[];
  /** The photos it starts and ends on. */
  start?: ChatVideoFrame | null;
  end?: ChatVideoFrame | null;
}

/** One of them as the card shows it: an element with all its files, or one file of the user's own. */
export interface OfferRefTile {
  key: string;
  /** The photo it starts or ends on. */
  frame?: "start" | "end";
  element: ChatVideoElement | null;
  photos: ChatVideoFrame[];
  videos: OfferRefs["videos"];
  audios: OfferRefs["audios"];
}

export const refsOf = (video: ChatVideoCard): OfferRefs => ({
  photos: video.referencePhotos ?? [], videos: video.referenceVideos ?? [], audios: video.referenceAudios ?? [],
  elements: video.elementMap ?? [], start: video.startFrame, end: video.endFrame,
});

/** The card's clip with these references in place of its own. */
export const withRefs = (video: ChatVideoCard, refs: OfferRefs): ChatVideoCard => ({
  ...video, referencePhotos: refs.photos, referenceVideos: refs.videos, referenceAudios: refs.audios, elementMap: refs.elements,
  startFrame: refs.start ?? null, endFrame: refs.end ?? null,
});

const ids = (files: readonly { kind: string; id: string }[]) => files.map((f) => `${f.kind}:${f.id}`).join();
/** The same files in the same order: the prompt written for one fits the other. */
export const sameRefs = (a: OfferRefs, b: OfferRefs): boolean =>
  ids(a.photos) === ids(b.photos) && ids(a.videos) === ids(b.videos) && ids(a.audios) === ids(b.audios)
  && a.start?.id === b.start?.id && a.end?.id === b.end?.id;

const at = <T,>(files: T[], places: number[] | undefined): T[] => (places ?? []).flatMap((n) => files[n - 1] ?? []);

/** The tiles, the user's own files first. The clip a continuation carries on is no tile: it is the video itself. */
export function refTiles(refs: OfferRefs, continued?: string | null): OfferRefTile[] {
  const owned = (key: "photos" | "videos" | "audios", index: number) => refs.elements.some((e) => e[key]?.includes(index + 1));
  const none = { element: null, photos: [], videos: [], audios: [] };
  return [
    ...(["start", "end"] as const).flatMap((frame) => {
      const photo = refs[frame];
      return photo ? [{ ...none, key: `frame:${frame}`, frame, photos: [photo] }] : [];
    }),
    ...refs.photos.flatMap((f, i) => (owned("photos", i) ? [] : [{ ...none, key: `photo:${f.id}`, photos: [f] }])),
    ...refs.videos.flatMap((f, i) => (owned("videos", i) || f.id === continued ? [] : [{ ...none, key: `video:${f.id}`, videos: [f] }])),
    ...refs.audios.flatMap((f, i) => (owned("audios", i) ? [] : [{ ...none, key: `audio:${f.id}`, audios: [f] }])),
    ...refs.elements.map((element) => ({
      key: `element:${element.slug}`, element,
      photos: at(refs.photos, element.photos), videos: at(refs.videos, element.videos), audios: at(refs.audios, element.audios),
    })),
  ];
}

type FileKey = "photos" | "videos" | "audios";

/** The files that stay, their places moved up among `elements`' own. */
function keepFiles(
  refs: OfferRefs, elements: ChatVideoElement[], stays: (key: FileKey, file: { id: string }, index: number) => boolean,
): OfferRefs {
  const filter = <T extends { id: string }>(files: T[], key: FileKey) => {
    const places = new Map<number, number>();
    const kept = files.filter((f, i) => {
      const stay = stays(key, f, i);
      if (stay) places.set(i + 1, places.size + 1);
      return stay;
    });
    return { kept, move: (old: number[] | undefined) => (old ?? []).flatMap((n) => places.get(n) ?? []) };
  };
  const photos = filter(refs.photos, "photos");
  const videos = filter(refs.videos, "videos");
  const audios = filter(refs.audios, "audios");
  return {
    ...refs, photos: photos.kept, videos: videos.kept, audios: audios.kept,
    elements: elements.map((e) => ({
      ...e, photos: photos.move(e.photos), videos: videos.move(e.videos),
      ...(e.audios ? { audios: audios.move(e.audios) } : {}),
    })),
  };
}

const withFiles = (refs: OfferRefs): OfferRefs => ({
  ...refs, elements: refs.elements.filter((e) => e.photos.length + e.videos.length + (e.audios?.length ?? 0) > 0),
});

/** The references without these tiles: their files go (unless another element left has them) and the places move up. */
export function dropTiles(refs: OfferRefs, tiles: readonly OfferRefTile[]): OfferRefs {
  const files = tiles.filter((t) => !t.frame);
  const elements = refs.elements.filter((e) => !files.some((t) => t.element?.slug === e.slug));
  const next = keepFiles(refs, elements, (key, file, i) =>
    !files.some((t) => t[key].some((f) => f.id === file.id)) || elements.some((e) => e[key]?.includes(i + 1)));
  const gone = (frame: "start" | "end") => tiles.some((t) => t.frame === frame);
  return { ...next, start: gone("start") ? null : refs.start, end: gone("end") ? null : refs.end };
}

/** The references whose files are still there (a made video's, read back later), and how many are gone. */
export function livingRefs(refs: OfferRefs): { refs: OfferRefs; gone: number } {
  const start = refs.start?.url ? refs.start : null;
  const end = refs.end?.url ? refs.end : null;
  const kept = withFiles(keepFiles(refs, refs.elements, (_key, file) => !!(file as { url?: string | null }).url));
  const count = (r: OfferRefs) => r.photos.length + r.videos.length + r.audios.length + (r.start ? 1 : 0) + (r.end ? 1 : 0);
  const next = { ...kept, start, end };
  return { refs: next, gone: count(refs) - count(next) };
}

/** What of the references a model leaves out: how many of each, and whether the clips' length is why. */
export interface RefsLeft {
  photos: number;
  videos: number;
  audios: number;
  end: boolean;
  tooLong: boolean;
}

/** The references a model takes, the first ones up to its limits: what its price, its prompt and its press count. */
export function takenRefs(refs: OfferRefs, model: AiVideoModel | null): { refs: OfferRefs; left: RefsLeft } {
  if (!model) return { refs, left: { photos: 0, videos: 0, audios: 0, end: false, tooLong: false } };
  const [, mostAudio] = referenceAudioSeconds(model);
  let tooLong = false;
  const held = { photos: 0, videos: 0, audios: 0, videoSeconds: 0, audioSeconds: 0 };
  const kept = withFiles(keepFiles(refs, refs.elements, (key, file) => {
    const seconds = (file as { seconds?: number | null }).seconds ?? 0;
    if (key === "photos") {
      if (!model.takes_reference_photos || held.photos >= (model.max_reference_photos ?? 0)) return false;
    } else if (key === "videos") {
      if (!model.takes_reference_video || held.videos >= (model.max_reference_videos ?? 0)) return false;
      if (held.videoSeconds + seconds > (model.max_reference_seconds ?? 0) + SECONDS_SLACK) {
        tooLong = true;
        return false;
      }
      held.videoSeconds += seconds;
    } else {
      if (!model.takes_reference_audio || held.audios >= (model.max_reference_audios ?? 0)) return false;
      if (mostAudio !== null && held.audioSeconds + seconds > mostAudio + 0.2) return false;
      held.audioSeconds += seconds;
    }
    held[key] += 1;
    return true;
  }));
  const end = refs.end && !model.frames.includes("last_frame") ? null : refs.end;
  return {
    refs: { ...kept, end },
    left: {
      photos: refs.photos.length - kept.photos.length, videos: refs.videos.length - kept.videos.length,
      audios: refs.audios.length - kept.audios.length, end: !!refs.end && !end, tooLong,
    },
  };
}

const sum = (files: readonly { seconds: number | null }[]) => files.reduce((total, f) => total + (f.seconds ?? 0), 0);

/**
 * The references with an element's live files after the rest, as many as the model takes: `left` counts those it has no
 * room for (or does not take). Unchanged with nothing to add: an element of words alone, a sample not read yet.
 */
export function addElement(refs: OfferRefs, item: Element, model: AiVideoModel): { refs: OfferRefs; added: number; left: number } {
  if (refs.elements.some((e) => e.slug === item.slug)) return { refs, added: 0, left: 0 };
  const next = { photos: [...refs.photos], videos: [...refs.videos], audios: [...refs.audios] };
  const entry = { photos: [] as number[], videos: [] as number[], audios: [] as number[] };
  let left = 0;
  const place = <T extends { id: string }>(files: T[], places: number[], file: T, room: boolean) => {
    const held = files.findIndex((f) => f.id === file.id);
    if (held >= 0) places.push(held + 1);
    else if (room) places.push(files.push(file));
    else left += 1;
  };
  const [, mostAudio] = referenceAudioSeconds(model);
  for (const file of item.images) {
    if (!file.available) continue;
    const seconds = file.durationSeconds ?? null;
    if (file.mediaType === "video") {
      place(next.videos, entry.videos, { kind: "library", id: file.assetId, seconds, url: file.url },
        !!model.takes_reference_video && seconds !== null && next.videos.length < (model.max_reference_videos ?? 0)
        && sum(next.videos) + seconds <= (model.max_reference_seconds ?? 0));
    } else if (file.mediaType === "audio") {
      place(next.audios, entry.audios, { kind: "library", id: file.assetId, seconds, name: file.fileName ?? null, url: file.url },
        !!model.takes_reference_audio && seconds !== null && next.audios.length < (model.max_reference_audios ?? 0)
        && (mostAudio === null || sum(next.audios) + seconds <= mostAudio + 0.2));
    } else {
      place(next.photos, entry.photos, { kind: "library", id: file.assetId, n: null, url: file.url },
        !!model.takes_reference_photos && next.photos.length < (model.max_reference_photos ?? 0));
    }
  }
  const added = entry.photos.length + entry.videos.length + entry.audios.length;
  if (!added) return { refs, added, left };
  const element = { slug: item.slug, name: item.name, category: item.category, ...entry };
  return { refs: { ...refs, ...next, elements: [...refs.elements, element] }, added, left };
}

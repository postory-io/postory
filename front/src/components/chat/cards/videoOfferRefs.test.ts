/** A checked offer's references as its Edit changes them: the places of what stays move with the files. */
import { describe, expect, it } from "vitest";

import type { AiVideoModel } from "@/services/aiVideos";
import type { Element } from "@/types/elements";

import { addElement, dropTiles, refTiles, type OfferRefs } from "./videoOfferRefs";

const photo = (id: string) => ({ kind: "library" as const, id, n: null, url: null });
const REFS: OfferRefs = {
  photos: [photo("own"), photo("shop"), photo("mia-1"), photo("mia-2")],
  videos: [{ kind: "chat_video", id: "part-1", seconds: 8 }],
  audios: [{ kind: "library", id: "voice", seconds: 8, name: "voice.mp3" }],
  elements: [
    { slug: "shop", name: "Shop", category: "location", photos: [2], videos: [] },
    { slug: "mia", name: "Mia", category: "character", photos: [3, 4], videos: [] },
    { slug: "mia-voice", name: "Mia voice", category: "voice", photos: [], videos: [], audios: [1] },
  ],
};
const MODEL = {
  takes_reference_photos: true, max_reference_photos: 5, takes_reference_audio: true, max_reference_audios: 3,
  max_reference_audio_seconds: 15, takes_reference_video: false,
} as AiVideoModel;
const element = (slug: string, files: { id: string; type?: "image" | "audio"; seconds?: number | null }[]) => ({
  id: slug, slug, name: slug, category: "location", text: "", voice: null,
  images: files.map((f) => ({ assetId: f.id, url: null, available: true, mediaType: f.type ?? "image", durationSeconds: f.seconds ?? null })),
}) as unknown as Element;

describe("videoOfferRefs", () => {
  it("shows an element as one tile, the user's own files first, never the clip it continues", () => {
    expect(refTiles(REFS, "part-1").map((t) => t.key)).toEqual(["photo:own", "element:shop", "element:mia", "element:mia-voice"]);
  });

  it("takes an element out with its files and moves the places of the rest", () => {
    const next = dropTiles(REFS, refTiles(REFS).filter((t) => t.key === "element:shop"));
    expect(next.photos.map((p) => p.id)).toEqual(["own", "mia-1", "mia-2"]);
    expect(next.elements.map((e) => [e.slug, e.photos, e.audios])).toEqual([["mia", [2, 3], undefined], ["mia-voice", [], [1]]]);
  });

  it("keeps a file another element left still has", () => {
    const shared = { ...REFS, elements: [...REFS.elements, { slug: "twin", name: "Twin", category: "character", photos: [3], videos: [] }] };
    const next = dropTiles(shared, refTiles(shared).filter((t) => t.key === "element:mia"));
    expect(next.photos.map((p) => p.id)).toEqual(["own", "shop", "mia-1"]);
    expect(next.elements.find((e) => e.slug === "twin")?.photos).toEqual([3]);
  });

  it("adds an element after the rest, as many files as the model takes, and says how many did not fit", () => {
    const added = addElement(REFS, element("cafe", [{ id: "c-1" }, { id: "c-2" }]), MODEL);
    expect([added.added, added.left]).toEqual([1, 1]);
    expect(added.refs.elements.at(-1)).toMatchObject({ slug: "cafe", photos: [5] });
    const loud = addElement(REFS, element("song", [{ id: "s-1", type: "audio", seconds: 12 }]), MODEL);
    expect([loud.added, loud.left, loud.refs]).toEqual([0, 1, REFS]);
    expect(addElement(REFS, element("words", []), MODEL)).toMatchObject({ added: 0, left: 0 });
  });
});

/** The library picker keeps an audio file to the networks that take one, alone. */
import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import en from "@/locales/en.json"
import type { MediaAsset } from "@/services/mediaLibrary"

import { libraryPickCap, libraryPickRefusal, videoFreePlaces } from "./libraryPickRules"

const intl = createIntl({ locale: "en", messages: en })

function asset(over: Partial<MediaAsset>): MediaAsset {
  return {
    id: "a1", url: "https://cdn.test/a1", media_type: "image", mime_type: "image/jpeg", file_size: 2048, file_name: "a.jpg",
    created_at: "2026-12-03T10:00:00Z", used_in_posts: 0, ...over,
  }
}

const song = asset({ id: "s1", media_type: "audio", mime_type: "audio/mpeg", file_name: "song.mp3" })
const wav = asset({ id: "s2", media_type: "audio", mime_type: "audio/wav", file_name: "take.wav" })
const photo = asset({ id: "p1" })

describe("libraryPickRefusal with audio", () => {
  it("refuses an audio file for an X-only post with the server's words", () => {
    expect(libraryPickRefusal(intl, [], [], song, ["x"])).toBe("X does not take audio files. Audio goes to: Mastodon, Telegram.")
    expect(libraryPickRefusal(intl, [], [], song, ["x", "mastodon"])).toBe("X does not take audio files. Audio goes to: Mastodon, Telegram.")
  })

  it("takes it where the network does, alone and in a type it takes", () => {
    expect(libraryPickRefusal(intl, [], [], song, ["mastodon"])).toBeNull()
    expect(libraryPickRefusal(intl, [], [], song, ["telegram"])).toBeNull()
    expect(libraryPickRefusal(intl, [], [photo], song, ["mastodon"])).toBe("Mastodon takes an audio file alone in its post.")
    expect(libraryPickRefusal(intl, [], [], wav, ["telegram"])).toBe("Telegram takes MP3 or M4A audio.")
  })

  it("takes it on a post with no account yet (judged once accounts are chosen)", () => {
    expect(libraryPickRefusal(intl, [], [], song, [])).toBeNull()
  })

  it("keeps a photo pick on X as it was", () => {
    expect(libraryPickRefusal(intl, [], [], photo, ["x"])).toBeNull()
  })
})

describe("libraryPickCap with audio", () => {
  it("holds a pick with an audio file to one file on Mastodon", () => {
    expect(libraryPickCap(4, [], ["mastodon"], [song])).toBe(1)
    expect(libraryPickCap(4, [], ["mastodon"], [photo])).toBe(4)
  })
})

describe("videoFreePlaces (the Generate video window's Variants cap)", () => {
  const video = { status: "uploaded" as const, mediaType: "video" as const }
  const image = { status: "uploaded" as const, mediaType: "image" as const }

  it("is one where a network takes one video, none once the post holds one", () => {
    expect(videoFreePlaces(4, [], ["x"])).toBe(1)
    expect(videoFreePlaces(4, [image], [])).toBe(1)
    expect(videoFreePlaces(4, [video], ["x"])).toBe(0)
    expect(videoFreePlaces(4, [{ ...video, status: "removed" as const }], ["x"])).toBe(1)
  })

  it("never passes the post's free places", () => {
    expect(videoFreePlaces(0, [], ["x"])).toBe(0)
  })
})

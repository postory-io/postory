/**
 * The composer refuses a delivery the backend would reject at the publish
 * boundary. Every rule here is a copy of `back/app/services/publish_media_preflight.py`
 * living on the wrong side of the wire, so the value of this file is (a) the
 * boundary counts and (b) the parity suite at the bottom, which reads the real
 * Python instead of a hardcoded copy of it.
 */
import { createIntl } from "react-intl"
import { describe, expect, test } from "vitest"

import en from "@/locales/en.json"

import { describeCrossStack, readBackendSource, readContract } from "@/test/support/backend"
import { postTypes, setNetworksCatalog, type NetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { threadsMaxVideoSeconds, TIKTOK_MAX_FRAME_RATE, TIKTOK_MAX_VIDEO_SIDE, TIKTOK_MIN_FRAME_RATE, TIKTOK_MIN_VIDEO_SIDE } from "@/lib/mediaTypes"

import {
  audioRulesError,
  imageTypeError,
  mediaRequiredError,
  mediaRulesError,
  threadsVideoSpecError,
  tiktokVideoSpecError,
  type AttachmentKinds,
} from "./postMediaCompatibility"
import { makePostMedia } from "@/test/factories"

// The catalog-driven rules, read for X and Bluesky: each old case still holds.
const xMediaCompatibilityError = (intl: Parameters<typeof mediaRulesError>[0], shape: AttachmentKinds, part?: number) =>
  mediaRulesError(intl, "x", shape, part)
const blueskyMediaCompatibilityError = (intl: Parameters<typeof mediaRulesError>[0], shape: AttachmentKinds, part?: number) =>
  mediaRulesError(intl, "bluesky", shape, part)

const enIntl = createIntl({ locale: "en", messages: en })

/** `images` counts every non-video attachment, GIFs included. */
function kinds(partial: Partial<AttachmentKinds>): AttachmentKinds {
  return { images: 0, videos: 0, gifs: 0, ...partial }
}

const X_AT_MOST_1_VIDEO = "X supports at most 1 video"
const X_AT_MOST_20_IMAGES = "X supports at most 20 images"
const X_ENTITY = "X supports up to 20 images, 1 GIF, or 1 video"
const X_MIXED = "X supports up to 20 images, 1 GIF, or 1 video, not mixed media"
const BLUESKY_MIXED = "Bluesky supports up to 4 images or 1 video, not mixed media"

describe("xMediaCompatibilityError", () => {
  test("an empty attachment set is publishable — a text-only post must never be blocked", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({}))).toBeNull()
  })

  test("20 images is exactly the cap, not one past it", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 20 }))).toBeNull()
  })

  test("a 21st image is refused before the request leaves the browser", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 21 }))).toBe(X_AT_MOST_20_IMAGES)
  })

  test("a single video is publishable", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ videos: 1 }))).toBeNull()
  })

  test("two videos cannot become one X entity", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ videos: 2 }))).toBe(X_AT_MOST_1_VIDEO)
  })

  test("an image plus a video is the mixed-media rejection, not an image-count one", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 1, videos: 1 }))).toBe(X_MIXED)
  })

  test("a lone GIF is publishable — GIFs arrive counted inside `images`", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 1, gifs: 1 }))).toBeNull()
  })

  test("two GIFs are refused even though two images would be fine", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 2, gifs: 2 }))).toBe(X_ENTITY)
  })

  test("a GIF next to a still image is refused — X allows one or the other", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 2, gifs: 1 }))).toBe(X_ENTITY)
  })

  test("a GIF next to a video reports the GIF rule, pinning branch precedence", () => {
    // Both the GIF branch and the mixed-media branch match this shape. The GIF
    // branch must win or the user is told to remove the wrong attachment.
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 1, videos: 1, gifs: 1 }))).toBe(X_ENTITY)
  })

  test("the video cap outranks everything, so a 2-video 5-image set names the video", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 5, videos: 2, gifs: 1 }))).toBe(
      X_AT_MOST_1_VIDEO,
    )
  })

  test("the thread-part suffix is appended verbatim so the user knows which part to fix", () => {
    const suffix = " in thread part 3"
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 21 }), 3)).toBe(
      `${X_AT_MOST_20_IMAGES}${suffix}`,
    )
    expect(xMediaCompatibilityError(enIntl, kinds({ videos: 2 }), 3)).toBe(
      `${X_AT_MOST_1_VIDEO}${suffix}`,
    )
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 2, gifs: 2 }), 3)).toBe(
      `${X_ENTITY}${suffix}`,
    )
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 1, videos: 1 }), 3)).toBe(
      `${X_MIXED}${suffix}`,
    )
  })

  test("a passing set gets no suffix-only string — null stays null", () => {
    expect(xMediaCompatibilityError(enIntl, kinds({ images: 20 }), 2)).toBeNull()
  })
})

describe("blueskyMediaCompatibilityError", () => {
  test("four images is exactly the cap", () => {
    expect(blueskyMediaCompatibilityError(enIntl, kinds({ images: 4 }))).toBeNull()
  })

  test("a fifth image is refused", () => {
    expect(blueskyMediaCompatibilityError(enIntl, kinds({ images: 5 }))).toBe(BLUESKY_MIXED)
  })

  test("two videos are refused", () => {
    expect(blueskyMediaCompatibilityError(enIntl, kinds({ videos: 2 }))).toBe(BLUESKY_MIXED)
  })

  test("mixing an image and a video is refused", () => {
    expect(blueskyMediaCompatibilityError(enIntl, kinds({ images: 1, videos: 1 }))).toBe(BLUESKY_MIXED)
  })

  test("a single video is publishable", () => {
    expect(blueskyMediaCompatibilityError(enIntl, kinds({ videos: 1 }))).toBeNull()
  })

  test("Bluesky has no GIF carve-out: five GIFs are five images and are refused", () => {
    // Mirrors the backend, which derives `image_count = len(items) - video_count`
    // for Bluesky and never inspects `image/gif`.
    expect(blueskyMediaCompatibilityError(enIntl, kinds({ images: 5, gifs: 5 }))).toBe(BLUESKY_MIXED)
    expect(blueskyMediaCompatibilityError(enIntl, kinds({ images: 4, gifs: 4 }))).toBeNull()
  })

  test("the thread-part suffix is appended verbatim", () => {
    expect(blueskyMediaCompatibilityError(enIntl, kinds({ images: 5 }), 2)).toBe(
      `${BLUESKY_MIXED} in thread part 2`,
    )
  })
})

/**
 * The user-facing consequence of a drift here is a publish that passes the
 * composer and then 400s from the API with a different sentence — so the strings
 * are asserted against the backend source, not against a copy of it.
 */
describeCrossStack("FE/BE media preflight parity", () => {
  const REJECTING_SHAPES: Array<{ platform: "x" | "bluesky"; kinds: AttachmentKinds }> = [
    { platform: "x", kinds: kinds({ videos: 2 }) },
    { platform: "x", kinds: kinds({ videos: 3 }) },
    { platform: "x", kinds: kinds({ images: 2, gifs: 2 }) },
    { platform: "x", kinds: kinds({ images: 2, gifs: 1 }) },
    { platform: "x", kinds: kinds({ images: 1, videos: 1, gifs: 1 }) },
    { platform: "x", kinds: kinds({ images: 1, videos: 1 }) },
    { platform: "x", kinds: kinds({ images: 4, videos: 1 }) },
    { platform: "x", kinds: kinds({ images: 21 }) },
    { platform: "bluesky", kinds: kinds({ images: 5 }) },
    { platform: "bluesky", kinds: kinds({ videos: 2 }) },
    { platform: "bluesky", kinds: kinds({ images: 1, videos: 1 }) },
    { platform: "bluesky", kinds: kinds({ images: 5, gifs: 5 }) },
  ]

  /** The back fills `{images}`, `{gifs}`, `{videos}` from its network catalog
   *  (`X.media`, `BLUESKY.media`); the contract carries the same counts. A
   *  sentence names its network first, so its counts are that network's. */
  function resolveCounts(template: string): string {
    const { networks } = readContract<NetworksCatalog>("networks")
    const network = networks.find((n) => template.startsWith(`${n.name} `))
    if (!network) return template
    const counts: Record<string, number> = {
      images: network.media.max_images,
      gifs: network.media.max_gifs,
      videos: network.media.max_videos,
    }
    return template.replace(/\{(images|gifs|videos)\}/g, (_, key: string) => String(counts[key]))
  }

  /** Every `detail=` / `detail=(...)` string literal in the preflight module and
   *  `publish_media_networks.py` (Bluesky's and LinkedIn's rules, split out of it),
   *  its count placeholders resolved. */
  function backendDetailStrings(): string[] {
    const src = ["app/services/publish_media_preflight.py", "app/services/publish_media_networks.py"]
      .map((path) => readBackendSource(path))
      .join("\n")
    const out: string[] = []
    // A `detail=` kwarg on its own line — never the docstring's ``HTTPException(detail=…)``.
    for (const match of src.matchAll(/\n\s+detail=\(?([\s\S]*?)\)?,\n\s*\)/g)) {
      const joined = [...match[1].matchAll(/(?:f?)"((?:\\.|[^"])*)"/g)]
        .map((m) => m[1])
        .join("")
      if (joined) out.push(resolveCounts(joined.replace(/\{suffix\}/g, "")))
    }
    return out
  }

  test("the backend still emits the four X + one Bluesky media strings this file mirrors", () => {
    const details = backendDetailStrings()
    expect(details).toContain(X_AT_MOST_1_VIDEO)
    expect(details).toContain(X_ENTITY)
    expect(details).toContain(X_MIXED)
    expect(details).toContain(X_AT_MOST_20_IMAGES)
    expect(details).toContain(BLUESKY_MIXED)
  })

  test.each(REJECTING_SHAPES)(
    "$platform rejects images=$kinds.images videos=$kinds.videos gifs=$kinds.gifs with a string the backend also emits",
    ({ platform, kinds: shape }) => {
      const message =
        platform === "x"
          ? xMediaCompatibilityError(enIntl, shape)
          : blueskyMediaCompatibilityError(enIntl, shape)

      expect(message).not.toBeNull()
      expect(backendDetailStrings()).toContain(message)
    },
  )
})

describe("imageTypeError (CHANNELS S5-T3)", () => {
  test("LinkedIn refuses a WebP image; JPEG, PNG and GIF pass", () => {
    expect(imageTypeError(enIntl, "linkedin", ["image/png", "image/webp"])).toBe("LinkedIn accepts JPEG, PNG and GIF images only")
    expect(imageTypeError(enIntl, "linkedin", ["image/jpeg", "image/png", "image/gif"])).toBeNull()
    expect(imageTypeError(enIntl, "linkedin", [])).toBeNull()
  })

  test("Instagram refuses a GIF from its catalog entry", () => {
    setNetworksCatalog(networksCatalog())
    expect(imageTypeError(enIntl, "instagram", ["image/gif"])).toBe("Instagram accepts JPEG, PNG and WebP images only")
    expect(imageTypeError(enIntl, "instagram", ["image/webp"])).toBeNull()
    expect(imageTypeError(enIntl, "x", ["image/gif"])).toBeNull()
  })
})

describe("threadsVideoSpecError", () => {
  const video = (facts: Record<string, number>) =>
    makePostMedia({ mediaType: "video", mimeType: "video/quicktime", ...facts })
  test("a six-minute video names Threads' 5-minute limit", () => {
    const media = [video({ durationSeconds: 360 })]
    expect(threadsVideoSpecError(enIntl, media)).toBe("Threads doesn't accept videos longer than 5 minutes")
  })

  test("a wide, slow or fast video passes: Threads fits it itself", () => {
    expect(threadsVideoSpecError(enIntl, [video({ width: 2784 })])).toBeNull()
    expect(threadsVideoSpecError(enIntl, [video({ frameRate: 120 })])).toBeNull()
    expect(threadsVideoSpecError(enIntl, [video({ frameRate: 15 })])).toBeNull()
  })

  test("a video inside the specs, without facts, or an image passes", () => {
    expect(threadsVideoSpecError(enIntl, [video({ durationSeconds: 299.9, width: 1920, frameRate: 59.94 })])).toBeNull()
    expect(threadsVideoSpecError(enIntl, [video({ frameRate: 23.976 })])).toBeNull()
    expect(threadsVideoSpecError(enIntl, [video({})])).toBeNull()
    expect(threadsVideoSpecError(enIntl, [makePostMedia({ mediaType: "image", width: 4000 })])).toBeNull()
  })
})

describeCrossStack("FE/BE Threads video limits parity", () => {
  const src = () => readBackendSource("app/services/publish_media_preflight.py")

  test("the longest video is the network registry's (back/contracts/networks.json)", () => {
    const { networks } = readContract<NetworksCatalog>("networks")
    expect(networks.find((n) => n.platform === "threads")?.media.max_video_seconds).toBe(threadsMaxVideoSeconds())
  })

  test("the backend emits the same sentence", () => {
    // The duration is interpolated on both sides: the catalog's 300 s, "5 minutes"
    // in the composer, `duration_label` in the preflight.
    expect(threadsVideoSpecError(enIntl, [makePostMedia({ mediaType: "video", durationSeconds: 999 })]))
      .toBe("Threads doesn't accept videos longer than 5 minutes")
    expect(src()).toContain('detail=f"Threads doesn\'t accept videos longer than {duration_label(THREADS_MAX_VIDEO_SECONDS)}{suffix}"')
  })
})

describe("tiktokVideoSpecError", () => {
  const video = (facts: Record<string, number>) => makePostMedia({ mediaType: "video", mimeType: "video/mp4", ...facts })

  test("a frame rate outside 23-60 fps or a side outside 360-4096 px is named", () => {
    expect(tiktokVideoSpecError(enIntl, [video({ frameRate: 15, width: 1080, height: 1920 })])).toBe("TikTok needs videos at 23-60 frames per second")
    expect(tiktokVideoSpecError(enIntl, [video({ frameRate: 120 })])).toBe("TikTok needs videos at 23-60 frames per second")
    expect(tiktokVideoSpecError(enIntl, [video({ width: 320, height: 568 })])).toBe("TikTok needs videos 360-4096 px wide and tall")
    expect(tiktokVideoSpecError(enIntl, [video({ width: 1080, height: 4097 })])).toBe("TikTok needs videos 360-4096 px wide and tall")
  })

  test("a video inside the spec, without facts, or an image passes", () => {
    expect(tiktokVideoSpecError(enIntl, [video({ frameRate: 30, width: 1080, height: 1920 })])).toBeNull()
    expect(tiktokVideoSpecError(enIntl, [video({ frameRate: 59.94, width: 360, height: 4096 })])).toBeNull()
    expect(tiktokVideoSpecError(enIntl, [video({ frameRate: 22.6 })])).toBeNull()
    expect(tiktokVideoSpecError(enIntl, [video({})])).toBeNull()
    expect(tiktokVideoSpecError(enIntl, [makePostMedia({ mediaType: "image", width: 5000 })])).toBeNull()
  })
})

describeCrossStack("FE/BE TikTok video limits parity", () => {
  test("the limits and sentences match networks/tiktok.py and publish_media_networks.py", () => {
    const src = readBackendSource("app/services/networks/tiktok.py")
    expect(src).toContain(`MIN_FRAME_RATE, MAX_FRAME_RATE = ${TIKTOK_MIN_FRAME_RATE}, ${TIKTOK_MAX_FRAME_RATE}`)
    expect(src).toContain(`MIN_VIDEO_SIDE, MAX_VIDEO_SIDE = ${TIKTOK_MIN_VIDEO_SIDE}, ${TIKTOK_MAX_VIDEO_SIDE}`)
    const checks = readBackendSource("app/services/publish_media_networks.py")
    expect(checks).toContain('f"TikTok needs videos at {tt.MIN_FRAME_RATE}-{tt.MAX_FRAME_RATE} frames per second"')
    expect(checks).toContain('f"TikTok needs videos {tt.MIN_VIDEO_SIDE}-{tt.MAX_VIDEO_SIDE} px wide and tall"')
  })
})

describe("the audio rule", () => {
  const mp3 = (fileSize = 1_000_000) => ({ mimeType: "audio/mpeg", fileSize })
  const wav = { mimeType: "audio/wav", fileSize: 1_000_000 }

  test("a network without audio names the ones that take it, as the server's audio_not_supported", () => {
    expect(mediaRulesError(enIntl, "x", kinds({ audios: [mp3()] })))
      .toBe("X does not take audio files. Audio goes to: Mastodon, Telegram.")
    expect(mediaRulesError(enIntl, "linkedin", kinds({ audios: [mp3()] })))
      .toBe("LinkedIn Personal does not take audio files. Audio goes to: Mastodon, Telegram.")
    expect(mediaRulesError(enIntl, "x", kinds({ audios: [mp3()] }), 2))
      .toBe("X does not take audio files. Audio goes to: Mastodon, Telegram. in thread part 2")
  })

  test("Mastodon and Telegram take one audio file alone", () => {
    expect(mediaRulesError(enIntl, "mastodon", kinds({ audios: [mp3()] }))).toBeNull()
    expect(mediaRulesError(enIntl, "telegram", kinds({ audios: [mp3()] }))).toBeNull()
    expect(mediaRulesError(enIntl, "mastodon", kinds({ audios: [mp3(), mp3()] }))).toBe("Mastodon takes 1 audio file a post.")
    expect(mediaRulesError(enIntl, "mastodon", kinds({ images: 1, audios: [mp3()] }))).toBe("Mastodon takes an audio file alone in its post.")
    expect(mediaRulesError(enIntl, "telegram", kinds({ videos: 1, audios: [mp3()] }))).toBe("Telegram takes an audio file alone in its post.")
  })

  test("Telegram takes MP3 or M4A only; Mastodon every type", () => {
    expect(mediaRulesError(enIntl, "telegram", kinds({ audios: [wav] }))).toBe("Telegram takes MP3 or M4A audio.")
    expect(mediaRulesError(enIntl, "telegram", kinds({ audios: [{ mimeType: "audio/x-m4a", fileSize: 10 }] }))).toBeNull()
    expect(mediaRulesError(enIntl, "mastodon", kinds({ audios: [wav] }))).toBeNull()
  })

  test("a file past the network's audio size is named in the server's words", () => {
    expect(audioRulesError(enIntl, "telegram", kinds({ audios: [mp3(51 * 1024 * 1024)] })))
      .toBe("Telegram accepts audio files up to 50 MB.")
    expect(audioRulesError(enIntl, "telegram", kinds({ audios: [mp3(50 * 1024 * 1024)] }))).toBeNull()
  })

  test("no audio, or no catalog entry, leaves the rest of the rules as they were", () => {
    expect(audioRulesError(enIntl, "x", kinds({ images: 2 }))).toBeNull()
    expect(audioRulesError(enIntl, "nowhere", kinds({ audios: [mp3()] }))).toBeNull()
    expect(mediaRulesError(enIntl, "x", kinds({ images: 21 }))).toBe(X_AT_MOST_20_IMAGES)
  })

  test("an audio file is media for a type that needs some", () => {
    const type = { media_required: true, media_kinds: ["image", "video", "audio"], required_kind: null } as unknown as Parameters<typeof mediaRequiredError>[3]
    expect(mediaRequiredError(enIntl, "telegram", kinds({ audios: [mp3()] }), type)).toBeNull()
    expect(mediaRequiredError(enIntl, "telegram", kinds({}), type)).toBe("Needs a photo or video")
  })
})

describe("what an empty post needs", () => {
  test("with no type chosen, any file the network can start from; a chosen type, its own", () => {
    const types = Object.fromEntries(postTypes("tiktok").map((type) => [type.id, type]))
    expect(mediaRequiredError(enIntl, "tiktok", kinds({}), types.video)).toBe("Needs a photo or video")
    expect(mediaRequiredError(enIntl, "tiktok", kinds({}), types.video, "video")).toBe("Needs a video")
    expect(mediaRequiredError(enIntl, "tiktok", kinds({}), types.photo, "photo")).toBe("Needs an image")
    // A cover image alone makes no YouTube video.
    expect(mediaRequiredError(enIntl, "youtube", kinds({}))).toBe("Needs a video")
  })
})

describe("a network that mixes photos, GIFs and videos under one total", () => {
  test("Discord: 10 files in all, whatever their kinds", () => {
    expect(mediaRulesError(enIntl, "discord", kinds({ images: 6, videos: 4 }))).toBeNull()
    expect(mediaRulesError(enIntl, "discord", kinds({ images: 6, videos: 5 }))).toBe("Discord supports up to 10 media items per post")
  })
})

describeCrossStack("FE/BE audio rule parity", () => {
  test("the sentences match publish_media_networks.audio_issues", () => {
    const src = readBackendSource("app/services/publish_media_networks.py")
    expect(src).toContain('f"{label} does not take audio files. Audio goes to: {takers}."')
    expect(src).toContain('f"{label} takes an audio file alone in its post."')
    expect(src).toContain('f"{label} takes {_either(names)} audio."')
    expect(src).toContain('f"{label} accepts audio files up to {size_label(cap)}."')
  })
})

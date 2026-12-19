import { afterEach, describe, expect, test } from "vitest"
import {
  composerVideoMax, isAvailableNetwork, postCardMediaMax, postCardVideoMax, postTypeFor, postTypes, setNetworksCatalog,
  studioMediaMax, studioVideoMax, withAudioCap,
} from "@/lib/networkLimits"
import { networksCatalog, networksCatalogWithout } from "@/test/factories/networks"

/** S7-T2: the posts-list card's media cap and the Studio card's
 *  video cap come from the catalog, never a literal. */
describe("media caps from the catalog", () => {
  afterEach(() => setNetworksCatalog(networksCatalog()))

  test("a posts-list card takes its network's cap, or its stored post type's", () => {
    setNetworksCatalog(networksCatalog())
    expect(postCardMediaMax("instagram")).toBe(20) // 2–20 go out as a carousel
    expect(postCardMediaMax("instagram", "carousel")).toBe(20)
    expect(postCardMediaMax("instagram", "reel")).toBe(1)
    expect(postCardMediaMax("x")).toBe(20)
    expect(postCardMediaMax("facebook", "post")).toBe(10)
    expect(postCardMediaMax(null)).toBe(10) // nothing known: the composer's own 10
  })

  test("a Studio card takes several videos only where every network does", () => {
    setNetworksCatalog(networksCatalog())
    expect(studioVideoMax(["instagram"])).toBe(20)
    expect(studioVideoMax(["x"])).toBe(1)
    expect(studioVideoMax(["bluesky"])).toBe(1)
    expect(studioVideoMax(["linkedin"])).toBe(1)
    expect(studioVideoMax(["instagram", "x"])).toBe(1)
    expect(studioVideoMax([null])).toBe(1)
  })

  test("a Studio card's caps keep each account's stored post type, the strictest", () => {
    setNetworksCatalog(networksCatalog())
    expect(studioVideoMax(["instagram"], ["reel"])).toBe(1) // a Reel is one video
    expect(studioVideoMax(["instagram"], ["carousel"])).toBe(20)
    expect(studioVideoMax(["instagram", "instagram"], ["carousel", "reel"])).toBe(1)
    expect(studioVideoMax(["x"], ["reel"])).toBe(1) // a type the network lacks: its own cap
    expect(studioMediaMax(["instagram"], ["reel"])).toBe(1)
    expect(studioMediaMax(["instagram"], ["carousel"])).toBe(20)
    expect(studioMediaMax(["instagram"])).toBe(20) // none stored: 2–20 go out as a carousel
    expect(studioMediaMax(["instagram", "bluesky"], ["carousel", undefined])).toBe(4)
    expect(studioMediaMax(["x"], ["reel"])).toBe(20)
  })

  test("the composer takes the widest ticked network's videos; each account's check names the narrower", () => {
    setNetworksCatalog(networksCatalog())
    expect(composerVideoMax(["instagram"])).toBe(20) // 2+ go out as a carousel
    expect(composerVideoMax(["instagram", "x"])).toBe(20) // X's own check flags its second video
    expect(composerVideoMax(["instagram"], ["carousel"])).toBe(20)
    expect(composerVideoMax(["instagram"], ["reel"])).toBe(1)
    expect(composerVideoMax(["instagram", "x"], ["reel", undefined])).toBe(1)
    expect(composerVideoMax(["x", "bluesky", "linkedin"])).toBe(1)
    expect(composerVideoMax([])).toBe(1)
    expect(composerVideoMax([null])).toBe(1)
  })

  test("a posts-list card takes its network's videos within its stored post type", () => {
    setNetworksCatalog(networksCatalog())
    expect(postCardVideoMax("instagram")).toBe(20)
    expect(postCardVideoMax("instagram", "carousel")).toBe(20)
    expect(postCardVideoMax("instagram", "reel")).toBe(1)
    expect(postCardVideoMax("x")).toBe(1)
    expect(postCardVideoMax(null)).toBe(1)
  })

  test("preserves a zero video allowance and narrower format caps for accounts", () => {
    const catalog = networksCatalog()
    const base = catalog.networks[0]
    catalog.networks.push({ ...base, platform: "photos_only", media: { ...base.media, max_videos: 0 } })
    setNetworksCatalog(catalog)
    expect(composerVideoMax(["photos_only"])).toBe(0)
    expect(postCardVideoMax("photos_only")).toBe(0)
    expect(studioVideoMax(["x", "photos_only"])).toBe(0)
    expect(composerVideoMax(["x", "photos_only"])).toBe(1)
    expect(postCardMediaMax({ platform: "mastodon", media_item_limit: 6 })).toBe(6)
    expect(postCardVideoMax({ platform: "mastodon", media_item_limit: 6 })).toBe(1)
    expect(postCardMediaMax({ platform: "mastodon", media_item_limit: null })).toBe(4)
    expect(studioMediaMax([{ platform: "instagram", media_item_limit: 30 }], ["reel"])).toBe(1)
  })

  test("an account can expand the default post while each explicit format keeps its cap", () => {
    const catalog = networksCatalog()
    const base = catalog.networks[0]
    const post = { ...base.post_types[0], id: "post", max_items: 4 }
    const network = { ...base, platform: "albums", media: { ...base.media, max_items_per_part: 4 } }
    catalog.networks.push(
      { ...network, post_types: [post] },
      { ...network, platform: "formats", post_types: [post, { ...post, id: "album" }] },
    )
    setNetworksCatalog(catalog)
    expect(postTypes({ platform: "albums", media_item_limit: 6 }).map(type => type.max_items)).toEqual([6])
    expect(postTypes({ platform: "formats", media_item_limit: 6 }).map(type => type.max_items)).toEqual([4, 4])
    expect(postTypes({ platform: "formats", media_item_limit: 2 }).map(type => type.max_items)).toEqual([2, 2])
  })

  test("a preview network is no channel for a user whose catalog lacks it", () => {
    setNetworksCatalog(networksCatalogWithout("facebook")) // a user's without it (a network in preview)
    expect(isAvailableNetwork("facebook")).toBe(false)
    expect(isAvailableNetwork("x")).toBe(true)
    setNetworksCatalog(networksCatalog()) // a user's with it
    expect(isAvailableNetwork("facebook")).toBe(true)
    setNetworksCatalog(null) // not loaded yet: every connected account's
    expect(isAvailableNetwork("facebook")).toBe(true)
  })

  test("an unchosen post type follows part 1's media as the send does", () => {
    setNetworksCatalog(networksCatalog())
    expect(postTypeFor("instagram", undefined, 2)?.id).toBe("carousel")
    expect(postTypeFor("instagram", null, 20)?.id).toBe("carousel")
    expect(postTypeFor("instagram", undefined, 1)?.id).toBe("post")
    expect(postTypeFor("instagram", undefined)?.id).toBe("post")
    // A choice stands, whatever the media.
    expect(postTypeFor("instagram", "post", 2)?.id).toBe("post")
    expect(postTypeFor("instagram", "reel", 2)?.id).toBe("reel")
    expect(postTypeFor("facebook", undefined, 3)?.id).toBe("post")
    expect(postTypeFor("x", undefined, 4)?.id).toBe("post")
  })
})

/** A post holding an audio file counts against its network's
 *  `max_audios`, as the library picker caps it. */
describe("the media counter with an audio file", () => {
  afterEach(() => setNetworksCatalog(networksCatalog()))

  test("an audio file holds Mastodon and Telegram to one file", () => {
    setNetworksCatalog(networksCatalog())
    expect(withAudioCap(4, ["mastodon"], true)).toBe(1)
    expect(withAudioCap(10, ["telegram"], true)).toBe(1)
    expect(withAudioCap(4, ["mastodon", "telegram"], true)).toBe(1)
    expect(withAudioCap(4, [{ platform: "mastodon", media_item_limit: null }], true)).toBe(1)
  })

  test("no audio, or a network that takes none, keeps the cap", () => {
    setNetworksCatalog(networksCatalog())
    expect(withAudioCap(4, ["mastodon"], false)).toBe(4)
    expect(withAudioCap(4, ["x"], true)).toBe(4) // X's own audio error says why
    expect(withAudioCap(4, ["x", "mastodon"], true)).toBe(1)
    expect(withAudioCap(4, [], true)).toBe(4)
  })
})

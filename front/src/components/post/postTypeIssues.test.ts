import { createIntl } from "react-intl"
import { describe, expect, test } from "vitest"
import en from "@/locales/en.json"
import { networksCatalog } from "@/test/factories/networks"
import { makePostMedia, makeVideoMedia } from "@/test/factories/posts"
import type { NetworkPostType } from "@/lib/networkLimits"
import type { PostMedia } from "@/types/post"
import { postTypeIssue, ratioLabel } from "./postTypeIssues"

const intl = createIntl({ locale: "en", messages: en })
const catalog = networksCatalog()
const types = (platform: string) => Object.fromEntries(
  catalog.networks.find((network) => network.platform === platform)!.post_types.map((type) => [type.id, type]),
) as Record<string, NetworkPostType>
const ig = types("instagram")
const fb = types("facebook")

function issue(type: NetworkPostType, items: PostMedia[], hasComments = false, platform = "instagram") {
  const videos = items.filter((item) => item.mediaType === "video").length
  return postTypeIssue(intl, platform, type, {
    kinds: { images: items.length - videos, videos, gifs: 0 },
    items,
    sizeOf: (item) => (item.width && item.height ? { width: item.width, height: item.height } : null),
    hasComments,
  })
}

describe("postTypeIssue", () => {
  test("a reel takes one video, never a photo", () => {
    expect(issue(ig.reel, [makePostMedia()])).toBe("Reel takes videos only")
    expect(issue(ig.reel, [makeVideoMedia()])).toBeNull()
    expect(issue(ig.reel, [makeVideoMedia(), makeVideoMedia()])).toBe("Reel takes one video")
  })

  test("a post takes one item, a carousel two to twenty", () => {
    expect(issue(ig.post, [makePostMedia(), makePostMedia()])).toBe("Post takes one photo or video")
    expect(issue(ig.carousel, [makePostMedia()])).toBe("Carousel needs at least 2 photos or videos")
    expect(issue(ig.carousel, [makePostMedia(), makePostMedia()])).toBeNull()
    expect(issue(ig.carousel, Array.from({ length: 21 }, () => makePostMedia()))).toBe("Carousel takes up to 20 photos or videos")
  })

  test("a feed photo outside 4:5–1.91:1 is refused; a story takes any shape; an unknown size is not judged", () => {
    const tall = makePostMedia({ width: 1080, height: 1920 })
    expect(issue(ig.post, [tall])).toBe("Post: photos must be between 4:5 and 1.91:1")
    expect(issue(ig.post, [makePostMedia({ width: 1080, height: 1350 })])).toBeNull()
    expect(issue(ig.story, [tall])).toBeNull()
    expect(issue(ig.post, [makePostMedia()])).toBeNull()
  })

  test("a story takes no comments", () => {
    expect(issue(ig.story, [makePostMedia()], true)).toBe("Story takes no comments: remove the other parts and the first comment")
    expect(issue(ig.post, [makePostMedia()], true)).toBeNull()
  })

  test("a Facebook post takes several photos; its reel one video", () => {
    expect(issue(fb.post, Array.from({ length: 10 }, () => makePostMedia()), true, "facebook")).toBeNull()
    expect(issue(fb.reel, [makePostMedia()], false, "facebook")).toBe("Reel takes videos only")
  })

  test("a type that needs a video refuses a photo alone (YouTube's cover), as the server's required_kind", () => {
    const video: NetworkPostType = { ...ig.post, id: "video", label: "Video", media_kinds: ["video", "image"], max_items: 2, required_kind: "video" }
    expect(issue(video, [makePostMedia()], false, "youtube")).toBe("Add a video — set its cover in YouTube settings")
    expect(issue(video, [makeVideoMedia(), makePostMedia()], false, "youtube")).toBeNull()
    expect(issue(video, [makeVideoMedia()], false, "youtube")).toBeNull()
  })

  test("a ratio reads as people write it", () => {
    expect(ratioLabel(0.8)).toBe("4:5")
    expect(ratioLabel(1.91)).toBe("1.91:1")
    expect(ratioLabel(9 / 16)).toBe("0.56:1")
    expect(ratioLabel(1)).toBe("1:1")
  })
})

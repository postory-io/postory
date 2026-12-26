/**
 * One post card per network: each network's own header, text
 * fold, media, action row, thread rail and comments, no invented counts in a
 * preview, waits in the time slot.
 */
import { describe, expect, test, vi } from "vitest"
import { makePostMedia, makeVideoMedia } from "@/test/factories/posts"
import { fireEvent, renderWithProviders, screen, userEvent, within } from "@/test/render"
import { NetworkPostCard } from "./NetworkPostCard"
import { accountAuthor, oneAccountNetwork } from "./oneAccount"
import { CARD_PLATFORMS, type CardPart, type CardPlatform, type NetworkPost } from "./types"

const author = { name: "Janet Page", handle: "janet", avatarUrl: null, verified: null }

function post(platform: CardPlatform, parts: CardPart[], extra: Partial<NetworkPost> = {}): NetworkPost {
  return { platform, author, parts, time: "now", link: null, ...extra }
}

const thread: CardPart[] = [
  { content: "Part one #launch", media: [], kind: "thread" },
  { content: "Part two", media: [], kind: "thread", delaySeconds: 300 },
  { content: "Read more on the blog", media: [], kind: "comment", delaySeconds: 3600 },
]

describe("NetworkPostCard", () => {
  test("X: a thread on one rail, waits in the time slot, the first comment tagged, no counts", () => {
    renderWithProviders(<NetworkPostCard post={post("x", thread)} />)
    const parts = screen.getAllByTestId("network-card-part")
    expect(parts).toHaveLength(3)
    expect(screen.getAllByTestId("network-card-rail")).toHaveLength(2)
    expect(within(parts[0]).getByText("now")).toBeInTheDocument()
    expect(within(parts[1]).getByText("in 5m")).toBeInTheDocument()
    expect(within(parts[2]).getByText("in 1h 5m")).toBeInTheDocument()
    expect(within(parts[2]).getByTestId("network-card-tag")).toHaveTextContent("First comment")
    expect(within(parts[0]).getByText("#launch")).toHaveAttribute("data-entity", "hashtag")
    // A preview of the user's own post invents no numbers.
    expect(screen.getByTestId("network-post-card").textContent).not.toMatch(/\d+(\.\d)?K/)
    expect(screen.queryByText("1/3")).not.toBeInTheDocument()
  })

  test("X cuts a long post at Show more, on its own line", async () => {
    const user = userEvent.setup()
    const long = Array.from({ length: 70 }, (_, i) => `word${i}`).join(" ")
    renderWithProviders(<NetworkPostCard post={post("x", [{ content: long, media: [] }])} />)
    expect(screen.getByTestId("network-card-text")).not.toHaveTextContent("word69")
    await user.click(screen.getByRole("button", { name: "Show more" }))
    expect(screen.getByTestId("network-card-text")).toHaveTextContent("word69")
  })

  // The user's own post outside the composer's preview: no like / comment / share row.
  const ENGAGEMENT = ".lucide-heart, .lucide-thumbs-up, .lucide-repeat-2, .lucide-message-circle, .lucide-message-circle-more, .lucide-message-square, .lucide-send, .lucide-forward, .lucide-share, .lucide-share-2, .lucide-bookmark, .lucide-star, .lucide-reply"
  test("the composer's preview keeps the action row", () => {
    const { container } = renderWithProviders(<NetworkPostCard post={post("x", [{ content: "Hello", media: [] }])} />)
    expect(container.querySelectorAll(ENGAGEMENT).length).toBeGreaterThan(0)
  })

  test.each(CARD_PLATFORMS)("%s: its own card, and hideEngagement drops the action row", (platform) => {
    const { container } = renderWithProviders(
      <NetworkPostCard hideAuthor hideEngagement post={post(platform, [{ content: "Hello", media: [] }])} />,
    )
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-network", platform)
    expect(container.querySelectorAll(ENGAGEMENT)).toHaveLength(0)
  })

  test("the gallery's counts show where given", () => {
    renderWithProviders(<NetworkPostCard post={post("x", [{ content: "Hi", media: [] }], { stats: { replies: 46, likes: 1900 } })} />)
    expect(screen.getByText("46")).toBeInTheDocument()
    expect(screen.getByText("1.9K")).toBeInTheDocument()
  })

  test("Facebook: later parts and the first comment as bubbles with Like · Reply", () => {
    renderWithProviders(<NetworkPostCard post={post("facebook", thread)} />)
    const comments = screen.getAllByTestId("network-card-comment")
    expect(comments).toHaveLength(2)
    expect(within(comments[1]).getByText("Janet Page")).toBeInTheDocument()
    expect(within(comments[1]).getByText("Reply")).toBeInTheDocument()
    expect(within(comments[1]).getByTestId("network-card-tag")).toHaveTextContent("First comment")
  })

  test("Instagram: the media first, the caption under the handle, comments inline", () => {
    renderWithProviders(<NetworkPostCard post={post("instagram", [{ ...thread[0], media: [makePostMedia()] }, thread[2]])} />)
    const card = screen.getByTestId("network-post-card")
    expect(within(card).getByTestId("network-card-frame")).toHaveAttribute("data-frame", "auto")
    expect(screen.getAllByTestId("network-card-text")[0]).toHaveTextContent(/^janet\s*Part one/)
    expect(screen.getByTestId("network-card-comment")).toHaveTextContent(/janet\s*Read more on the blog/)
  })

  test("Instagram: counts beside heart and comment, comment meta with likes, a reel whole on black, a story under its own chrome", () => {
    const video = makePostMedia({ id: "v1", mediaType: "video", mimeType: "video/mp4", durationSeconds: 69 })
    const parts = [{ ...thread[0], media: [video] }, thread[2]]
    const reel = { id: "reel", label: "Reel", frame: "vertical", caption: true, comments: true } as NonNullable<NetworkPost["postType"]>
    const { unmount } = renderWithProviders(
      <NetworkPostCard post={post("instagram", parts, { postType: reel, stats: { likes: 88, replies: 4, commentLikes: 8 } })} />,
    )
    expect(screen.getByTestId("network-card-frame")).toHaveAttribute("data-frame", "vertical")
    // Whole on plain black bars, never over a grey blur; its still a second in (a title card often opens blank).
    const tile = screen.getByTestId("media-video")
    expect(tile).toHaveClass("object-contain")
    expect(screen.getByTestId("network-card-frame").querySelector("canvas")).toBeNull()
    expect(tile.getAttribute("src")).toMatch(/#t=1$/)
    expect(screen.getByText("88")).toBeInTheDocument()
    expect(screen.getByText("4")).toBeInTheDocument()
    expect(screen.getByTestId("network-card-comment-meta")).toHaveTextContent(/in 1h\s*8 likes\s*Reply\s*First comment/)
    expect(screen.queryByText("1/1")).not.toBeInTheDocument()
    unmount()

    const story = { ...reel, id: "story", label: "Story", caption: false, comments: false }
    renderWithProviders(<NetworkPostCard post={post("instagram", parts, { postType: story })} />)
    expect(screen.getByTestId("network-card-story-chrome")).toHaveTextContent(/janet.*Send message/)
    expect(screen.getByTestId("media-video")).toHaveClass("object-contain")
    expect(screen.getByTestId("network-card-frame").querySelector("canvas")).not.toBeNull()
    expect(screen.queryByTestId("network-card-comment")).not.toBeInTheDocument()
  })

  test("LinkedIn folds at …more and takes no thread", async () => {
    const user = userEvent.setup()
    const long = "A".repeat(50) + " " + "word ".repeat(60)
    renderWithProviders(<NetworkPostCard post={post("linkedin", [{ content: long, media: [] }])} />)
    await user.click(screen.getByRole("button", { name: "more" }))
    expect(screen.queryByRole("button", { name: "more" })).not.toBeInTheDocument()
    expect(screen.queryByTestId("network-card-rail")).not.toBeInTheDocument()
  })

  test("in a host card: no author line on part 1, a click opens the editor, Show more does not", async () => {
    const user = userEvent.setup()
    const onOpen = vi.fn()
    const long = Array.from({ length: 70 }, (_, i) => `word${i}`).join(" ")
    renderWithProviders(
      <NetworkPostCard hideAuthor onOpen={onOpen} post={{ ...post("x", [{ content: long, media: [] }, thread[1]]), time: null }} />,
    )
    const parts = screen.getAllByTestId("network-card-part")
    expect(within(parts[0]).queryByText("Janet Page")).not.toBeInTheDocument()
    expect(within(parts[1]).getByText("Janet Page")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Show more" }))
    expect(onOpen).not.toHaveBeenCalled()
    await user.click(screen.getByText("Part two"))
    expect(onOpen).toHaveBeenCalledOnce()
  })
})

test("LinkedIn: no Follow on the user's own post, followers under the name (else the headline), the reactions row", () => {
  const own = post("linkedin", [{ content: "Hi", media: [] }], { stats: { likes: 88, replies: 4, reposts: 8 } })
  const { unmount } = renderWithProviders(<NetworkPostCard post={{ ...own, author: { ...author, followers: 2871, headline: "Founder" } }} />)
  expect(screen.queryByText("Follow")).not.toBeInTheDocument()
  expect(screen.getByText("2,871 followers")).toBeInTheDocument()
  expect(screen.queryByText("Founder")).not.toBeInTheDocument()
  expect(screen.getByText("4 comments · 8 reposts")).toBeInTheDocument()
  unmount()
  renderWithProviders(<NetworkPostCard post={{ ...own, follow: true, author: { ...author, headline: "Founder" } }} />)
  expect(screen.getByText("Follow")).toBeInTheDocument()
  expect(screen.getByText("Founder")).toBeInTheDocument()
})

test("TikTok in a host card keeps the host's editor and media, not an empty frame", () => {
  renderWithProviders(
    <NetworkPostCard hideAuthor post={post("tiktok", [{ content: "Clip", media: [] }])} firstText={<textarea aria-label="caption" />} firstMedia={<div data-testid="host-media" />} />,
  )
  expect(screen.getByRole("textbox", { name: "caption" })).toBeInTheDocument()
  expect(screen.getByTestId("host-media")).toBeInTheDocument()
  expect(screen.queryByTestId("network-card-frame")).not.toBeInTheDocument()
  expect(screen.getByText("original sound - janet")).toBeInTheDocument()
})

describe("one account → its network's card", () => {
  test("exactly one account on a network with a card", () => {
    expect(oneAccountNetwork(1, "threads")).toBe("threads")
    expect(oneAccountNetwork(2, "threads")).toBeNull()
    expect(oneAccountNetwork(0, "x")).toBeNull()
    expect(oneAccountNetwork(1, "myspace")).toBeNull()
  })

  test("an account named as its network names it", () => {
    expect(accountAuthor({ platform_username: "@janet", platform_display_name: "Janet", platform_avatar_url: "a.png", verified_type: "blue" }))
      .toEqual({ name: "Janet", handle: "janet", avatarUrl: "a.png", verified: "blue", followers: null })
    expect(accountAuthor({ platform_username: "janet" }).name).toBe("janet")
    // A YouTube channel's subscribers, LinkedIn's followers: the card's author line.
    expect(accountAuthor({ platform_username: "chan", followers_count: 1200 }).followers).toBe(1200)
  })
})

describe("the four new networks' cards", () => {
  test("Mastodon: @user@server under the name, the content warning folds the text until opened, a thread on its rail", async () => {
    const user = userEvent.setup()
    const toot = post("mastodon", thread, {
      author: { ...author, handle: "janet@example.com" },
      settings: { spoiler_text: "Spoilers", visibility: "unlisted" },
    })
    renderWithProviders(<NetworkPostCard post={toot} />)
    expect(screen.getAllByText("@janet@example.com")).toHaveLength(3)
    expect(screen.getAllByTestId("network-card-rail")).toHaveLength(2)
    expect(screen.getAllByTestId("network-card-content-warning")[0]).toHaveTextContent("Spoilers")
    expect(screen.queryByText("Part two")).not.toBeInTheDocument()
    await user.click(within(screen.getAllByTestId("network-card-part")[1]).getByRole("button", { name: "Show more" }))
    expect(screen.getByText("Part two")).toBeInTheDocument()
    expect(screen.queryByText("#launch")).not.toBeInTheDocument()
  })

  test("Telegram: bubbles under the chat's name, a reply quotes the part before, no made-up views", () => {
    const parts = [thread[0], thread[2]]
    const { unmount } = renderWithProviders(<NetworkPostCard post={post("telegram", parts)} />)
    const bubbles = screen.getAllByTestId("network-card-part")
    expect(bubbles).toHaveLength(2)
    expect(within(bubbles[0]).getByText("Janet Page")).toBeInTheDocument()
    expect(within(bubbles[1]).getByTestId("network-card-reply-quote")).toHaveTextContent(/Janet Page\s*Part one #launch/)
    expect(within(bubbles[1]).getByTestId("network-card-tag")).toHaveTextContent("First comment")
    // A sample's views would be a number Telegram never showed (#9).
    expect(screen.getByTestId("network-post-card").textContent).not.toMatch(/\d+(\.\d)?K/)
    unmount()
  })

  test("Pinterest: the empty frame asks for media; the title, the link's domain and the board from the settings", () => {
    renderWithProviders(
      <NetworkPostCard
        post={post("pinterest", [{ content: "Ten ideas", media: [] }], {
          settings: { title: "Cosy reading nook", link: "https://www.example.com/nook?ref=1" },
          choiceLabel: "Home ideas",
        })}
      />,
    )
    expect(screen.getByTestId("network-card-frame")).toHaveTextContent("Add a photo or video")
    expect(screen.getByTestId("network-card-pin-title")).toHaveTextContent("Cosy reading nook")
    expect(screen.getByTestId("network-card-pin-link")).toHaveTextContent(/^example\.com$/)
    expect(screen.getByTestId("network-card-board")).toHaveTextContent("Home ideas")
    expect(screen.queryByText("Save")).not.toBeInTheDocument()
  })

  test("Snapchat: a Spotlight shows its text and link on the snap; a Saved Story its title and no caption", () => {
    const link = "https://www.example.com/a?ref=1"
    const spotlight = { id: "spotlight", label: "Spotlight", frame: "vertical", caption: true, comments: false } as NonNullable<NetworkPost["postType"]>
    const { unmount } = renderWithProviders(
      <NetworkPostCard post={post("snapchat", [{ content: "Morning run", media: [] }], { postType: spotlight, settings: { link, title: "Runs" } })} />,
    )
    expect(screen.getByTestId("network-card-frame")).toHaveTextContent("Add a photo or video")
    expect(screen.getByTestId("network-card-frame")).toHaveTextContent("Morning run")
    expect(screen.getByTestId("network-card-snap-link")).toHaveTextContent(/^example\.com$/)
    expect(screen.queryByTestId("network-card-snap-title")).not.toBeInTheDocument()
    unmount()
    renderWithProviders(
      <NetworkPostCard
        post={post("snapchat", [{ content: "Morning run", media: [makePostMedia()] }], {
          postType: { ...spotlight, id: "saved_story", label: "Saved Story", caption: false }, settings: { link, title: "Runs" },
        })}
      />,
    )
    expect(screen.getByTestId("network-card-snap-title")).toHaveTextContent("Runs")
    expect(screen.getByTestId("network-card-no-caption")).toHaveTextContent("Saved Story shows no caption")
    expect(screen.getByTestId("network-card-frame")).not.toHaveTextContent("Morning run")
    expect(screen.queryByTestId("network-card-snap-link")).not.toBeInTheDocument()
  })

  test("Google Business Profile: an event's title and dates over the text and its button; an offer's code and no button", () => {
    const event = { id: "event", label: "Event", frame: "auto", caption: true, comments: false } as NonNullable<NetworkPost["postType"]>
    const { unmount } = renderWithProviders(
      <NetworkPostCard
        post={post("google_business", [{ content: "Join us", media: [makePostMedia()] }], {
          postType: event,
          settings: { event_title: "Open day", event_start: "2026-11-28T10:00", event_end: "2026-11-28T18:00", call_to_action: "BOOK" },
        })}
      />,
    )
    expect(screen.getByTestId("network-card-gbp-header")).toHaveTextContent(/Open day\s*Nov 28/)
    expect(screen.getByTestId("network-card-gbp-button")).toHaveTextContent("Book")
    expect(screen.getByTestId("network-card-media")).toBeInTheDocument()
    unmount()
    renderWithProviders(
      <NetworkPostCard
        post={post("google_business", [{ content: "20% off", media: [] }], {
          postType: { ...event, id: "offer", label: "Offer" },
          settings: { event_title: "Black Friday", offer_coupon_code: "BF20", call_to_action: "BOOK" },
        })}
      />,
    )
    expect(screen.getByTestId("network-card-gbp-code")).toHaveTextContent("BF20")
    expect(screen.queryByTestId("network-card-gbp-button")).not.toBeInTheDocument()
  })
})

describe("YouTube's card", () => {
  const landscape = makeVideoMedia(10_000_000, { width: 1920, height: 1080, durationSeconds: 95 })

  test("a regular video: the 16:9 player with the cover over it, the title from the settings, Unlisted and the first hashtags — no made-up counts", () => {
    const cover = makePostMedia({ position: 1 })
    renderWithProviders(
      <NetworkPostCard
        post={post("youtube", [{ content: "How we film #studio #behindthescenes #craft #more", media: [landscape, cover] }], {
          settings: { title: "Inside the studio", privacy_status: "unlisted", tags: ["hidden-tag"] },
        })}
      />,
    )
    const frame = screen.getByTestId("network-card-frame")
    expect(frame).toHaveAttribute("data-frame", "landscape")
    expect(within(frame).getByTestId("media-video")).toHaveAttribute("poster", cover.publicUrl)
    expect(within(frame).getByTestId("network-card-yt-duration")).toHaveTextContent("1:35")
    expect(screen.getByTestId("network-card-yt-title")).toHaveTextContent("Inside the studio")
    expect(screen.getByTestId("network-card-yt-privacy")).toHaveTextContent("Unlisted")
    // No sample views or likes beside the channel's real subscriber count.
    // The box says "Description" in place of YouTube's time; the hashtags stay.
    expect(screen.getByTestId("network-card-yt-meta")).toHaveTextContent(/^#studio\s*#behindthescenes\s*#craft$/)
    expect(screen.getByTestId("network-card-yt-description")).toHaveTextContent(/^Description/)
    expect(screen.queryByText(/\d+ views?/)).not.toBeInTheDocument()
    expect(screen.getByText("Subscribe")).toBeInTheDocument()
    // The tags field is never shown to viewers.
    expect(screen.queryByText(/hidden-tag/)).not.toBeInTheDocument()
  })

  test("YouTube's play button and length chip go once the video plays", async () => {
    const user = userEvent.setup()
    renderWithProviders(<NetworkPostCard post={post("youtube", [{ content: "Hi", media: [landscape] }])} />)
    expect(screen.getByTestId("network-card-yt-duration")).toBeInTheDocument()
    await user.click(screen.getByTestId("media-play"))
    expect(screen.getByTestId("network-card-yt-duration")).toBeInTheDocument()
    fireEvent.play(screen.getByTestId("media-video"))
    expect(screen.queryByTestId("network-card-yt-duration")).not.toBeInTheDocument()
    expect(screen.getAllByRole("button", { name: "Pause video" })).toHaveLength(1)
  })

  test("no title yet: the placeholder, but only where the settings are known; no video: the empty player asks for one", () => {
    const { unmount } = renderWithProviders(<NetworkPostCard post={post("youtube", [{ content: "Hello", media: [] }])} />)
    expect(screen.queryByTestId("network-card-yt-title")).not.toBeInTheDocument()
    unmount()
    renderWithProviders(<NetworkPostCard post={post("youtube", [{ content: "Hello", media: [] }], { settings: { privacy_status: null } })} />)
    expect(screen.getByTestId("network-card-yt-title")).toHaveTextContent("Add a title")
    expect(screen.getByTestId("network-card-frame")).toHaveTextContent("Add a video")
    expect(screen.queryByTestId("network-card-yt-privacy")).not.toBeInTheDocument()
  })

  // Which video is a Short: isYouTubeShort's own cases (mediaLayout.test).
  test.each([
    ["vertical, 59 s", { width: 1080, height: 1920, durationSeconds: 59 }, "short"],
    ["vertical, 5 min", { width: 1080, height: 1920, durationSeconds: 300 }, "landscape"],
  ])("%s → the %s frame", (_, facts, frame) => {
    renderWithProviders(
      <NetworkPostCard post={post("youtube", [{ content: "Hi", media: [makeVideoMedia(10_000_000, facts)] }], { settings: { title: "Clip", privacy_status: "private" } })} />,
    )
    expect(screen.getByTestId("network-card-frame")).toHaveAttribute("data-frame", frame)
    // Every frame shows the video whole: a square Short on black, as the Shorts player does.
    expect(screen.getByTestId("media-video")).toHaveClass("object-contain")
    expect(screen.getByTestId("network-card-yt-title")).toHaveTextContent("Clip")
    expect(screen.getByTestId("network-card-yt-privacy")).toHaveTextContent("Private")
  })

  test("the description folds at ...more and opens on it", async () => {
    const user = userEvent.setup()
    const long = Array.from({ length: 40 }, (_, i) => `word${i}`).join(" ")
    renderWithProviders(<NetworkPostCard post={post("youtube", [{ content: long, media: [landscape] }])} />)
    expect(screen.getByTestId("network-card-text")).not.toHaveTextContent("word39")
    await user.click(screen.getByRole("button", { name: "more" }))
    expect(screen.getByTestId("network-card-text")).toHaveTextContent("word39")
  })

  test("Instagram carousel: the host's controls move the shown slide (the view going with it) and remove it", async () => {
    const user = userEvent.setup()
    const media = ["a", "b", "c"].map((id) => makePostMedia({ id }))
    const onReorder = vi.fn()
    const onRemove = vi.fn()
    renderWithProviders(<NetworkPostCard post={post("instagram", [{ content: "Hi", media }])} carouselEdit={{ onReorder, onRemove }} />)
    expect(screen.getByTestId("carousel-slide-move-earlier")).toBeDisabled()
    await user.click(screen.getByTestId("carousel-slide-move-later"))
    expect(onReorder).toHaveBeenCalledWith(["b", "a", "c"])
    expect(screen.getByTestId("gallery-carousel-counter")).toHaveTextContent("2/3")
    await user.click(screen.getByTestId("carousel-slide-remove"))
    expect(onRemove).toHaveBeenCalledWith("b")
  })

  // Instagram, Pinterest, TikTok, a Facebook reel and a Short drew a still under a ▶ that did nothing.
  test.each([...CARD_PLATFORMS.filter((p) => p !== "google_business"), "facebook reel", "youtube short"] as const)("%s: the post's video plays in its card", (name) => {
    const [platform, kind] = name.split(" ") as [CardPlatform, string | undefined]
    const size = kind === "short" || platform === "tiktok" ? { width: 1080, height: 1920 } : { width: 1920, height: 1080 }
    const video = { ...makeVideoMedia(1000, { durationSeconds: 10 }), ...size }
    const extra = kind === "reel" ? { postType: { id: "reel", label: "Reel", frame: "vertical" } as NetworkPost["postType"] } : {}
    renderWithProviders(<NetworkPostCard post={post(platform, [{ content: "Hi", media: [video] }], extra)} />)
    expect(screen.getByTestId("media-play")).toBeEnabled()
  })

  test("Instagram carousel: turning the slide stops its video, and a slide off view takes no focus", () => {
    const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {})
    const media = [makeVideoMedia(1000, { id: "v1" }), makePostMedia({ id: "m2" })]
    renderWithProviders(<NetworkPostCard post={post("instagram", [{ content: "Hi", media }])} />)
    const video = screen.getByTestId("media-video")
    expect(video.closest("[inert]")).toBeNull()
    pause.mockClear()
    fireEvent.keyDown(screen.getByTestId("gallery-carousel"), { key: "ArrowRight" })
    expect(pause.mock.contexts).toEqual([video])
    expect(video.closest("[inert]")).not.toBeNull()
    pause.mockRestore()
  })

  test("Instagram carousel: no slide controls without the host's", () => {
    const media = ["a", "b"].map((id) => makePostMedia({ id }))
    renderWithProviders(<NetworkPostCard post={post("instagram", [{ content: "Hi", media }])} />)
    expect(screen.queryByTestId("carousel-slide-move")).not.toBeInTheDocument()
    expect(screen.queryByTestId("carousel-slide-remove")).not.toBeInTheDocument()
  })
})

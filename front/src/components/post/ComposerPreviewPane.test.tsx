/**
 * The preview shows what one delivery sends. A reply to a received reply sends its
 * own parts only (`post_plan.effective_delivery_plan`), so its preview must show no
 * finisher and no first comment.
 */
import { afterEach, describe, expect, test, vi } from "vitest"

import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { renderWithProviders, screen } from "@/test/render"
import type { ComposerView } from "@/components/post/composerContext"
import type { Post } from "@/types/post"

import { ComposerPreviewPane } from "./ComposerPreviewPane"

const connector = {
  id: "c1",
  platform: "x",
  platform_username: "alice",
  platform_avatar_url: null,
  verified_type: null,
}

function view(initialPost?: Partial<Post>): ComposerView {
  return {
    variantConnectors: [],
    activeCopyTarget: "shared",
    composerConnector: connector,
    effectivePartsFor: () => [{ content: "Thanks for asking", mediaIds: [], delaySeconds: null }],
    canonicalParts: () => [{ content: "Thanks for asking", mediaIds: [], delaySeconds: null }],
    newPostMedia: [],
    threadMedia: [],
    threadInitialParts: [],
    settingsForConnection: () => ({ isGhost: false }),
    firstComment: "Link in the comment",
    firstCommentDelaySeconds: null,
    commentOverrides: {},
    publishPrefs: {
      c1: { finisher_enabled: true, finisher_text: "Follow me", finisher_min_parts: 1, finisher_delay_seconds: null },
    },
    ensurePublishPrefs: vi.fn(),
    user: null,
    newPostIsGhost: false,
    sessionId: null,
    initialPost: initialPost as Post | undefined,
  } as unknown as ComposerView
}

describe("ComposerPreviewPane", () => {
  test("a post shows its finisher and first comment", () => {
    renderWithProviders(<ComposerPreviewPane c={view()} />)
    expect(screen.getByText("Follow me")).toBeInTheDocument()
    expect(screen.getByText("Link in the comment")).toBeInTheDocument()
  })

  test("a reply to a received reply shows its own parts only", () => {
    renderWithProviders(
      <ComposerPreviewPane c={view({ replyTo: { text: "Question?", url: "https://x.com/a/status/1" } as Post["replyTo"] })} />,
    )
    expect(screen.getByText("Thanks for asking")).toBeInTheDocument()
    expect(screen.queryByText("Follow me")).not.toBeInTheDocument()
    expect(screen.queryByText("Link in the comment")).not.toBeInTheDocument()
  })
})

/** S7-T10: an API/AI draft with no post type follows its media,
 *  as the server and the calendar do — 2 images on Instagram are a carousel. */
describe("ComposerPreviewPane — an unchosen Instagram post type", () => {
  afterEach(() => setNetworksCatalog(networksCatalog()))

  const media = (id: string) => ({
    id, publicUrl: `https://cdn.example/${id}.jpg`, mediaType: "image", mimeType: "image/jpeg", fileSize: 1,
    fileName: `${id}.jpg`, status: "uploaded", position: 0, uploadedAt: null, expiresAt: null,
  })

  function instagram(postType?: string, ids = ["m1", "m2"]): ComposerView {
    const ig = { ...connector, id: "ig1", platform: "instagram" }
    const parts = [{ content: "Caption", mediaIds: ids, delaySeconds: null }]
    return {
      ...view(),
      composerConnector: ig,
      newPostMedia: ids.map(media),
      effectivePartsFor: () => parts,
      canonicalParts: () => parts,
      publishPrefs: {},
      settingsForConnection: () => ({ isGhost: false, networkSettings: postType ? { post_type: postType } : {} }),
      channelStateOf: () => "draft",
      patchConnectionPlatformSettings: vi.fn(),
    } as unknown as ComposerView
  }

  const chosen = () => screen.getByTestId("post-type-picker").querySelector("[data-state=on]")?.textContent

  test("two images and no type show Carousel; one shows Post", () => {
    setNetworksCatalog(networksCatalog())
    const { unmount } = renderWithProviders(<ComposerPreviewPane c={instagram()} />)
    expect(chosen()).toBe("Carousel")
    unmount()
    renderWithProviders(<ComposerPreviewPane c={instagram(undefined, ["m1"])} />)
    expect(chosen()).toBe("Post")
  })

  test("a chosen type stands whatever the media", () => {
    setNetworksCatalog(networksCatalog())
    renderWithProviders(<ComposerPreviewPane c={instagram("post")} />)
    expect(chosen()).toBe("Post")
  })
})

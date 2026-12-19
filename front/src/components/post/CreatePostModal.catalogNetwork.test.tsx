/**
 * Stage 6 — a network the composer has no code for, known only from its
 * catalog entry (a TikTok-like one: no threads, a video required, a privacy
 * level the user must pick). The composer shows its settings panel, disables
 * "+ Add post" with the reason, lists each issue and keeps the primary
 * off until they are met — every bit of it read from the catalog.
 */
import { vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

import { CreatePostModal } from "@/components/post/CreatePostModal"
import { setNetworksCatalog, type NetworkDescriptor } from "@/lib/networkLimits"
import { makeConnector, makeXConnector } from "@/test/factories/connectors"
import { networksCatalog } from "@/test/factories/networks"
import { makePost, makePostSegment, makeVideoMedia } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent, waitFor, within } from "@/test/render"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"

/** The fixture network: its whole behaviour in the composer is this entry. */
function shortVideoNetwork(): NetworkDescriptor {
  const base = networksCatalog().networks.find((network) => network.platform === "threads")!
  return {
    ...base,
    platform: "clipsy",
    label: "Clipsy",
    name: "Clipsy",
    order: 90,
    paused: false,
    counting: "code_points",
    limits: { base: 2200, links: null, premium: null },
    thread_mode: "none",
    first_comment: false,
    formatting: "plain",
    capabilities: Object.fromEntries(Object.keys(base.capabilities).map((name) => [name, "unsupported"])) as NetworkDescriptor["capabilities"],
    media: {
      ...base.media,
      max_images: 0, max_gifs: 0, max_videos: 1, max_items_per_part: 1, mix_images_and_video: false,
    },
    post_types: [{
      id: "video", label: "Video", max_items: 1, media_kinds: ["video"], media_required: true, title_field: null,
      min_items: 0, caption: true, comments: true, frame: "auto", image_aspect: null,
    }],
    settings_schema: {
      title: "ClipsySettings",
      type: "object",
      additionalProperties: false,
      required: ["privacy_level", "video_title"],
      properties: {
        privacy_level: {
          title: "Privacy Level",
          type: "string",
          enum: ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "SELF_ONLY"],
          "x-postory-no-default": true,
          "x-postory-applies-to": "first_part",
        },
        video_title: {
          title: "Video Title",
          type: "string",
          "x-postory-no-default": true,
          "x-postory-applies-to": "first_part",
        },
        disable_comment: {
          title: "Disable Comment",
          type: "boolean",
          default: false,
          "x-postory-applies-to": "first_part",
        },
      },
    },
  }
}

const clipsy = makeConnector({
  platform: "clipsy",
  platform_username: "tina",
  text_limits: { limit: 2200, publish_limit: 2200 },
} as Partial<ConnectorResponse>)

function openModal(initialPost: Post, connectors: ConnectorResponse[] = [clipsy]) {
  return renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={connectors} filterConnectionId={null}
      onPostCreated={vi.fn()} initialPost={initialPost} initialScheduledPosts={[]}
    />,
    { auth: true, referenceData: true },
  )
}

const planRead = () => act(async () => {})

/** The footer's issues, opened from its "N issue(s)" button. */
async function issues(user: ReturnType<typeof userEvent.setup>): Promise<string[]> {
  await user.click(await screen.findByRole("button", { name: /^\d+ issues?$/ }))
  return screen.getAllByTestId("composer-issue").map((item) => item.textContent ?? "")
}

beforeEach(() => {
  const catalog = networksCatalog()
  setNetworksCatalog({ ...catalog, networks: [...catalog.networks, shortVideoNetwork()] })
})

describe("a network known only from its catalog entry", () => {
  it("shows its settings, refuses a thread with the reason, and blocks the primary on its needs", async () => {
    const user = userEvent.setup({ delay: null })
    openModal(makePost({ content: "Behind the scenes", socialConnectionId: clipsy.id }))
    await planRead()

    // Its settings panel, opened by itself: the privacy level has no default.
    const panel = await screen.findByTestId("network-settings-panel")
    expect(panel).toHaveAttribute("data-platform", "clipsy")
    const privacy = within(panel).getByRole("combobox", { name: "Privacy Level" })
    expect(privacy).toHaveAttribute("aria-invalid", "true")
    expect(privacy).toHaveTextContent("Choose…")
    expect(within(panel).getByText("Disable Comment")).toBeInTheDocument()

    // No threads there: "+ Add post" is off and says why.
    const addPart = screen.getByTestId("composer-add-part")
    expect(addPart).toBeDisabled()
    expect(addPart).toHaveAccessibleDescription("Threads and comments aren't available on Clipsy")

    // Its post type needs a video: the issue is listed and the primary is off.
    expect(await issues(user)).toEqual(["Clipsy @tina: Needs a video"])
    expect(screen.getByTestId("composer-primary")).toBeDisabled()
  })

  it("with its video attached, the privacy level and then the title are the issue until each is set", async () => {
    const user = userEvent.setup({ delay: null })
    openModal(makePost({ content: "Behind the scenes", socialConnectionId: clipsy.id, media: [makeVideoMedia()] }))
    await planRead()

    expect(await issues(user)).toEqual(["Clipsy @tina: choose Privacy Level in its settings"])
    expect(screen.getByTestId("composer-primary")).toBeDisabled()
    await user.keyboard("{Escape}")

    const panel = screen.getByTestId("network-settings-panel")
    await user.click(within(panel).getByRole("combobox", { name: "Privacy Level" }))
    await user.click(await screen.findByRole("option", { name: "SELF_ONLY" }))

    // A typed field is added, not chosen.
    expect(await issues(user)).toEqual(["Clipsy @tina: add Video Title in its settings"])
    await user.keyboard("{Escape}")
    // Required and empty: the field itself is red, not only the issue.
    const title = within(panel).getByRole("textbox", { name: "Video Title" })
    expect(title).toHaveAttribute("aria-invalid", "true")
    await user.type(title, "Studio tour")
    expect(title).not.toHaveAttribute("aria-invalid")

    await waitFor(() => expect(screen.queryByRole("button", { name: /^\d+ issues?$/ })).not.toBeInTheDocument())
    expect(screen.getByTestId("composer-primary")).toBeEnabled()
  })
})

describe("the preview, per network, its avatars the editor's version tabs", () => {
  const x = makeXConnector({ platform_username: "alice" })
  const preview = () => screen.getByTestId("composer-preview")
  const avatar = (handle: string) => within(preview()).getByRole("button", { name: new RegExp(`^Preview for @${handle} on `) })
  const tab = (id: string) => document.querySelector<HTMLElement>(`[data-version-target="${id}"]`)!

  it("switches the account from its avatars and the version tabs alike; a network with no threads shows part 1 only", async () => {
    const user = userEvent.setup({ delay: null })
    openModal(makePost({
      content: "Part one here.",
      isThread: true,
      segments: [makePostSegment({ content: "Part two here." })],
      socialConnectionId: x.id,
      perConnectionSettings: { [clipsy.id]: { target: true } },
    }), [x, clipsy])
    await planRead()

    // All channels previews the first channel: X, its whole thread.
    expect(await screen.findByTestId("composer-preview-network")).toHaveTextContent("How it looks on X")
    expect(preview()).toHaveTextContent("Part two here.")
    expect(screen.queryByTestId("composer-preview-first-only")).not.toBeInTheDocument()

    // Its avatar picks Clipsy, and the editor's tab follows: one choice.
    await user.click(avatar("tina"))
    expect(tab(clipsy.id)).toHaveAttribute("aria-selected", "true")
    expect(avatar("tina")).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByTestId("composer-preview-network")).toHaveTextContent("How it looks on Clipsy")
    // Part 1 alone goes out there: its tab says so, nothing blocks it.
    expect(screen.queryByTestId("composer-preview-first-only")).not.toBeInTheDocument()
    expect(screen.getByTestId("one-part-note")).toHaveTextContent("Clipsy takes no multi-part posts: only part 1 goes out here.")
    expect(screen.getByTestId("composer-inherited-text")).not.toHaveTextContent("Part two here.")
    expect(preview()).toHaveTextContent("Part one here.")
    expect(preview()).not.toHaveTextContent("Part two here.")

    // The version tab picks the preview's account back.
    await user.click(tab(x.id))
    expect(avatar("alice")).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByTestId("composer-preview-network")).toHaveTextContent("How it looks on X")
    expect(preview()).toHaveTextContent("Part two here.")
  })
})

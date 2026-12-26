/**
 * TikTok set up in the composer's own settings: nothing chosen
 * for the owner the first time (TikTok's Content Sharing Guidelines), one press
 * for all of it, and the account's last choice already there on the next post.
 */
import { vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

import { http, HttpResponse } from "msw"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { makeConnector } from "@/test/factories/connectors"
import { networksCatalog } from "@/test/factories/networks"
import { makePost, makeVideoMedia } from "@/test/factories/posts"
import { api } from "@/test/msw/base"
import { server } from "@/test/msw/server"
import { act, screen, userEvent, waitFor } from "@/test/render"
import { renderWith } from "@/test/render/providers"

let account = 0
/** TikTok does not answer while it is down. */
const service = { down: false }
/** A fresh id each time: what an account allows is read once for the page. */
function open({ last = {}, creator = {}, options = ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "SELF_ONLY"], settings = {} }: {
  last?: Record<string, unknown>; creator?: Record<string, unknown>; options?: string[]; settings?: Record<string, unknown>
} = {}) {
  const tiktok = makeConnector({ id: `tt-${++account}`, platform: "tiktok", platform_username: "tina" })
  server.use(
    http.get(api("/api/accounts/:id/publish-prefs"), ({ params }) =>
      HttpResponse.json({ connection_id: params.id, supported: true, finisher_enabled: false, finisher_text: null,
        finisher_delay_seconds: null, finisher_min_parts: 2, last_settings: last })),
    http.get(api("/api/sets"), () => HttpResponse.json([])),
    http.get(api("/api/accounts/tiktok/:id/creator"), () => service.down ? HttpResponse.json({ detail: "Down" }, { status: 400 }) : HttpResponse.json({
      can_create: false,
      options: options.map((value) => ({ value, label: value, detail: null })),
      creator: { nickname: "Tina T", username: "tina", avatar_url: null, max_video_seconds: 600, comment_disabled: false,
        duet_disabled: false, stitch_disabled: false, can_upload: true, ...creator },
    })),
  )
  renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={[tiktok]} filterConnectionId={null} onPostCreated={vi.fn()} initialScheduledPosts={[]}
      initialPost={makePost({
        socialConnectionId: tiktok.id,
        content: "A clip",
        media: [makeVideoMedia()],
        perConnectionSettings: { [tiktok.id]: { target: true, networkSettings: settings } },
      })}
    />,
    { auth: true, referenceData: true },
  )
}

const audience = () => screen.findByRole("combobox", { name: /Who can view this video/ })
const issue = () => screen.queryByRole("button", { name: /^\d+ issues?$/ })

beforeEach(() => {
  service.down = false
  setNetworksCatalog(networksCatalog())
})

describe("TikTok in the composer", () => {
  it("chooses nothing for the owner the first time, and one press allows everything the account allows", async () => {
    const user = userEvent.setup({ delay: null })
    open({ creator: { duet_disabled: true } })
    expect(await audience()).toHaveTextContent("Select who can view")
    expect(screen.getByRole("checkbox", { name: "Comment" })).not.toBeChecked()
    await waitFor(() => expect(issue()).not.toBeNull())

    await user.click(await screen.findByTestId("tiktok-allow-all"))
    expect(await audience()).toHaveTextContent("Everyone")
    expect(screen.getByRole("checkbox", { name: "Comment" })).toBeChecked()
    expect(screen.getByRole("checkbox", { name: "Stitch" })).toBeChecked()
    // Turned off in TikTok itself: shown, never ours to turn on.
    expect(screen.getByRole("checkbox", { name: "Duet" })).toBeDisabled()
    expect(screen.getByRole("checkbox", { name: "Duet" })).not.toBeChecked()
    expect(screen.queryByTestId("tiktok-allow-all")).toBeNull()
    await waitFor(() => expect(issue()).toBeNull())
  })

  it("opens the next post with the account's last choice, the post's own choice winning over it", async () => {
    const user = userEvent.setup({ delay: null })
    open({ last: { privacy_level: "PUBLIC_TO_EVERYONE", allow_comment: true, allow_stitch: true }, settings: { allow_stitch: false } })
    await act(async () => {})
    await waitFor(() => expect(issue()).toBeNull())
    // Nothing is missing, so the block stays closed until its owner wants it.
    await user.click(await screen.findByRole("button", { name: /tina/, expanded: false }))
    expect(await audience()).toHaveTextContent("Everyone")
    expect(screen.getByRole("checkbox", { name: "Comment" })).toBeChecked()
    expect(screen.getByRole("checkbox", { name: "Stitch" })).not.toBeChecked()
    expect(screen.queryByTestId("tiktok-allow-all")).toBeNull()
  })

  it("reads the account again on Retry when TikTok did not answer", async () => {
    const user = userEvent.setup({ delay: null })
    service.down = true
    open()
    const retry = await screen.findByRole("button", { name: "Retry" })
    expect(await audience()).toBeDisabled()

    service.down = false
    await user.click(retry)
    await waitFor(async () => expect(await audience()).toBeEnabled())
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull()
  })

  it("asks again when the account no longer allows the audience it was given", async () => {
    open({ last: { privacy_level: "PUBLIC_TO_EVERYONE" }, options: ["FOLLOWER_OF_CREATOR", "SELF_ONLY"] })
    await waitFor(() => expect(issue()).not.toBeNull())
  })

  it("keeps branded content from a private audience", async () => {
    const user = userEvent.setup({ delay: null })
    open({ settings: { privacy_level: "SELF_ONLY", brand_organic_toggle: true } })
    await user.click(await screen.findByRole("button", { name: /tina/, expanded: false }))
    expect(await screen.findByRole("checkbox", { name: "Branded content" })).toBeDisabled()
    expect(screen.getByTestId("tiktok-declaration")).toHaveTextContent("Music Usage Confirmation")
  })
})

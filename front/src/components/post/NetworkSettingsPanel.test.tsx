import { useState } from "react"
import { describe, expect, test, vi } from "vitest"
import { makeConnector } from "@/test/factories"
import { networksCatalog } from "@/test/factories/networks"
import { renderWithProviders, screen, userEvent } from "@/test/render"
import { NetworkSettingsPanel } from "./NetworkSettingsPanel"
import { fieldState, settingFields } from "./networkSettingsSchema"
import { settingsPatch, settingsValues } from "./ComposerNetworkSettings"
import { DEFAULT_PLATFORM_SETTINGS, settingsPayload } from "./useComposerPlatformSettings"

const x = makeConnector({ platform: "x", platform_username: "xacct" })
const threads = makeConnector({ platform: "threads", platform_username: "thacct" })
const bluesky = makeConnector({ platform: "bluesky", platform_username: "skyacct" })
const POST = { isThread: false, hasMedia: false }

/** The panel over live state, as the composer holds it. */
function Harness({ connector, initial = {}, onPatch }: {
  connector: typeof x
  initial?: Record<string, unknown>
  onPatch?: (patch: Record<string, unknown>) => void
}) {
  const [values, setValues] = useState<Record<string, unknown>>(initial)
  return (
    <NetworkSettingsPanel
      connector={connector}
      values={values}
      onChange={(patch) => {
        onPatch?.(patch)
        setValues((previous) => ({ ...previous, ...patch }))
      }}
      context={POST}
    />
  )
}

async function expand(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { expanded: false }))
}

describe("NetworkSettingsPanel (generated from the settings schema)", () => {
  test("X: a Community edit in progress marks its field as owning Escape, so the modal stays open", async () => {
    const user = userEvent.setup()
    renderWithProviders(<Harness connector={x} onPatch={vi.fn()} />)
    await expand(user)
    const field = screen.getByRole("textbox", { name: /Community/ })
    expect(field).not.toHaveAttribute("data-escape-local")
    await user.type(field, "123")
    expect(field).toHaveAttribute("data-escape-local")
    await user.keyboard("{Escape}")
    expect(field).not.toHaveAttribute("data-escape-local")
    expect(field).toHaveValue("")
  })

  test("Escape in a plain text setting leaves the field and keeps its value; the block owns it, so the modal stays open", async () => {
    const user = userEvent.setup()
    const mastodon = makeConnector({ platform: "mastodon", platform_username: "toot" })
    renderWithProviders(<Harness connector={mastodon} />)
    await expand(user)
    const field = screen.getByRole("textbox", { name: /warning/i })
    await user.type(field, "spoilers")
    expect(field).toHaveFocus()
    // What CreatePostModal's onEscapeKeyDown reads before it offers "Discard post?".
    expect(field.closest("[data-escape-local]")).not.toBeNull()
    await user.keyboard("{Escape}")
    expect(field).not.toHaveFocus()
    expect(field).toHaveValue("spoilers")
  })

  test("a private Telegram channel with no @username is named by its title", () => {
    const telegram = makeConnector({ platform: "telegram", platform_username: null, platform_display_name: "QA Channel" })
    renderWithProviders(<Harness connector={telegram} />)
    expect(screen.getByRole("region", { name: "Publishing settings for QA Channel" })).toBeInTheDocument()
  })

  test("YouTube: the panel says the post text is the description and links YouTube's terms; X's has no such line", async () => {
    const user = userEvent.setup()
    const { unmount } = renderWithProviders(<Harness connector={makeConnector({ platform: "youtube", platform_username: "chan" })} />)
    if (screen.queryByRole("button", { expanded: false, name: /chan/ })) await expand(user)
    expect(screen.getByText(/The post text is the video's description/)).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "YouTube Terms of Service" })).toHaveAttribute("href", "https://www.youtube.com/t/terms")
    expect(screen.getByRole("link", { name: "Google Privacy Policy" })).toHaveAttribute("href", "https://policies.google.com/privacy")
    // Who sees the video has no default: the user picks it (III.E.3.e).
    expect(screen.getByRole("combobox", { name: /Visibility/ })).toHaveTextContent("Choose…")
    unmount()
    renderWithProviders(<Harness connector={x} />)
    await expand(user)
    expect(screen.queryByRole("link", { name: /Terms of Service/ })).toBeNull()
  })

  test("X: collapsed by default; opens to the community and who-can-reply controls and saves a choice", async () => {
    const user = userEvent.setup()
    const onPatch = vi.fn()
    renderWithProviders(<Harness connector={x} onPatch={onPatch} />)
    expect(screen.getByText("X settings")).toBeInTheDocument()
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument()

    await expand(user)
    // The app's Select, its label shown beside it (no native menus).
    const reply = screen.getByRole("combobox", { name: /Who can reply/ })
    expect(reply.tagName).toBe("BUTTON")
    expect(reply).toHaveTextContent("Everyone")
    // Share with followers needs a community: hidden until one is set.
    expect(screen.queryByRole("checkbox", { name: /Share with followers/ })).not.toBeInTheDocument()

    await user.click(reply)
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Everyone", "Accounts you follow", "Only accounts you mention", "Your subscribers", "Verified accounts",
    ])
    await user.click(screen.getByRole("option", { name: "Accounts you follow" }))
    expect(onPatch).toHaveBeenLastCalledWith({ reply_settings: "following" })
    // The header names what differs from the defaults.
    expect(screen.getByRole("button", { expanded: true })).toHaveTextContent("Who can reply: Accounts you follow")
  })

  test("Threads: topic, ghost and reply control; ghost is off for a thread with its reason", async () => {
    const user = userEvent.setup()
    renderWithProviders(
      <NetworkSettingsPanel connector={threads} values={{}} onChange={vi.fn()} context={{ isThread: true, hasMedia: false }} />,
    )
    await expand(user)
    expect(screen.getByRole("combobox", { name: /Who can reply/ })).toHaveTextContent("Everyone")
    expect(screen.getByRole("switch", { name: "Ghost post for @thacct" })).toBeDisabled()
    // Its reason in words under it, not only on hover.
    expect(screen.getByText("Only for a single post, not a thread")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Topic" })).toHaveAttribute("placeholder", "Add a topic")
  })

  test("Bluesky: picking selected groups reveals the groups with one ticked, and the last stays ticked", async () => {
    const user = userEvent.setup()
    const onPatch = vi.fn()
    renderWithProviders(<Harness connector={bluesky} onPatch={onPatch} />)
    await expand(user)
    expect(screen.queryByRole("group", { name: "Allow replies from" })).not.toBeInTheDocument()
    expect(screen.getByRole("switch", { name: "Allow quote posts" })).toBeChecked()

    await user.click(screen.getByRole("combobox", { name: /Who can reply/ }))
    await user.click(screen.getByRole("option", { name: "Selected groups" }))
    // The backend refuses a custom gate with no group: the first is ticked with it.
    expect(onPatch).toHaveBeenLastCalledWith({ reply_gate: "custom", reply_allow: ["mention"] })
    const mention = screen.getByRole("checkbox", { name: "Only accounts you mention" })
    expect(mention).toBeChecked()
    expect(mention).toBeDisabled()

    await user.click(screen.getByRole("checkbox", { name: "Your followers" }))
    expect(onPatch).toHaveBeenLastCalledWith({ reply_allow: ["mention", "follower"] })
    expect(mention).toBeEnabled()
    await user.click(screen.getByRole("switch", { name: "Allow quote posts" }))
    expect(onPatch).toHaveBeenLastCalledWith({ allow_quotes: false })
    // A switched-off checkbox reads as off in the header, never as its bare label.
    expect(screen.getByRole("button", { expanded: true })).toHaveTextContent("Allow quote posts: off")
  })

  test("hides the fields the single-account bar already shows; nothing left renders nothing", () => {
    const { container } = renderWithProviders(
      <NetworkSettingsPanel
        connector={makeConnector({ platform: "linkedin" })}
        values={{}}
        onChange={vi.fn()}
        context={POST}
      />,
    )
    expect(container).toBeEmptyDOMElement()
  })
})

describe("the composer's side of the panel", () => {
  test("a panel change keeps the old pairings and lands network settings in networkSettings", () => {
    const current = { ...DEFAULT_PLATFORM_SETTINGS, topicTag: "ai" }
    expect(settingsPatch(current, { is_ghost: true })).toEqual({ isGhost: true, topicTag: null })
    expect(settingsPatch(current, { community_id: null })).toEqual({ communityId: null, shareWithFollowers: true })
    expect(settingsPatch(current, { reply_control: "mentioned_only" }))
      .toEqual({ networkSettings: { reply_control: "mentioned_only" } })
    expect(settingsValues({ ...current, networkSettings: { reply_control: "mentioned_only" } }))
      .toMatchObject({ topic_tag: "ai", reply_control: "mentioned_only", is_ghost: false })
  })

  test("a trial reel shows for a Reel only and ends when the type changes", () => {
    const reel = { ...DEFAULT_PLATFORM_SETTINGS, networkSettings: { post_type: "reel", trial_reel: "auto" } }
    expect(settingsPatch(reel, { post_type: "story" })).toEqual({ networkSettings: { post_type: "story", trial_reel: "off" } })
    expect(settingsPatch(reel, { post_type: "reel" })).toEqual({})
    expect(settingsPatch(reel, { share_to_feed: false }).networkSettings).toMatchObject({ trial_reel: "auto" })

    const schema = networksCatalog().networks.find((n) => n.platform === "instagram")!.settings_schema
    const fields = settingFields("instagram", schema)
    const trial = fields.find((field) => field.name === "trial_reel")!
    expect(fieldState(trial, fields, { post_type: "post" }, POST).hidden).toBe(true)
    expect(fieldState(trial, fields, { post_type: "reel" }, POST).hidden).toBe(false)
  })

  test("the save sends each network's own schema fields as connection_platform_settings", () => {
    const settings = {
      ...DEFAULT_PLATFORM_SETTINGS,
      networkSettings: { reply_settings: "following", reply_control: "x", reply_gate: "custom", reply_allow: ["follower"] },
    }
    expect(settingsPayload("x", settings)).toEqual({
      communityId: null, shareWithFollowers: true, networkSettings: { reply_settings: "following" },
    })
    expect(settingsPayload("bluesky", settings)).toEqual({
      networkSettings: { reply_gate: "custom", reply_allow: ["follower"] },
    })
    expect(settingsPayload("bluesky", DEFAULT_PLATFORM_SETTINGS)).toBeNull()
    expect(settingsPayload("threads", settings)).toEqual({ topicTag: null, isGhost: false, networkSettings: { reply_control: "x" } })
  })
})

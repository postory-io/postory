/**
 * Auto-plug: the composer's section — set before the post goes
 * out, gated per network, saved on its own while a delivery watches, read-only
 * once it fired — and the chip that says where each delivery stands.
 */
import { describe, expect, test, vi } from "vitest"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

import { http, HttpResponse } from "msw"
import { createIntl } from "react-intl"
import { AutoPlugChip } from "@/components/post/AutoPlugChip"
import { AutoPlugField } from "@/components/post/AutoPlugField"
import { PublishedDeliveries } from "@/components/post/PublishedDeliveries"
import { AUTO_PLUG_DEFAULT, autoPlugToSave } from "@/components/post/autoPlug"
import { capabilityGate } from "@/lib/capabilities"
import { makeLinkedInConnector, makeXConnector } from "@/test/factories/connectors"
import { api } from "@/test/msw/base"
import { server } from "@/test/msw/server"
import { fireEvent, renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import type { ConnectorResponse } from "@/types/connector"
import type { AutoPlug, AutoPlugRun } from "@/types/post"

function run(overrides: Partial<AutoPlugRun> = {}): AutoPlugRun {
  return {
    id: "run-1", deliveryKind: "scheduled", deliveryId: "sp-1", socialConnectionId: "c-1", platform: "x",
    status: "watching", likes: 3, minLikes: 10, likesAtFire: null, deadlineAt: "2026-11-22T12:00:00Z",
    replyStatus: "none", replyUrl: null, repostStatus: "none", errorCode: null, reason: null, deleted: false,
    ...overrides,
  }
}

function renderField(props: {
  value?: AutoPlug | null
  connectors?: ConnectorResponse[]
  runs?: AutoPlugRun[]
  postId?: string
} = {}) {
  const connectors = props.connectors ?? [makeXConnector({ id: "c-1", platform_username: "maker" })]
  const onChange = vi.fn()
  const onClose = vi.fn()
  renderWithProviders(
    <AutoPlugField
      value={props.value === undefined ? AUTO_PLUG_DEFAULT : props.value}
      onChange={onChange}
      connectors={connectors}
      runs={props.runs}
      postId={props.postId ?? "post-1"}
      replyGate={capabilityGate(connectors, "auto_plug_reply")}
      repostGate={capabilityGate(connectors, "auto_plug_repost")}
      onClose={onClose}
    />,
  )
  return { onChange, onClose }
}

describe("AutoPlugField", () => {
  test("before the post goes out it edits the composer's plug: threshold, reply, repost", async () => {
    const user = userEvent.setup()
    const { onChange } = renderField()
    expect(screen.getByText("When this post gets")).toBeInTheDocument()
    expect(screen.getByTestId("auto-plug-no-action")).toHaveTextContent("Add a reply or tick Repost it.")

    fireEvent.change(screen.getByTestId("auto-plug-likes"), { target: { value: "25" } })
    expect(onChange).toHaveBeenLastCalledWith({ ...AUTO_PLUG_DEFAULT, minLikes: 25 })

    fireEvent.change(screen.getByTestId("auto-plug-reply"), { target: { value: "More here" } })
    expect(onChange).toHaveBeenLastCalledWith({ ...AUTO_PLUG_DEFAULT, reply: "More here" })

    await user.click(screen.getByTestId("auto-plug-repost"))
    expect(onChange).toHaveBeenLastCalledWith({ ...AUTO_PLUG_DEFAULT, repost: true })
    expect(screen.queryByTestId("auto-plug-save")).not.toBeInTheDocument()
  })

  test("a mixed selection names where it runs as soon as the section opens", () => {
    renderField({ connectors: [makeXConnector({ id: "c-1" }), makeLinkedInConnector({ id: "c-2" })] })
    expect(screen.getByTestId("auto-plug-only-on")).toHaveTextContent("Auto-plug runs on X only — LinkedIn doesn't allow it.")
    expect(screen.getByTestId("auto-plug-no-action")).toBeInTheDocument()
    expect(screen.getByTestId("auto-plug-reply")).toBeEnabled()
  })

  test("a network that takes neither action keeps its controls off and says why", () => {
    renderField({
      value: { ...AUTO_PLUG_DEFAULT, repost: true },
      connectors: [makeLinkedInConnector({ id: "c-2" })],
    })
    expect(screen.getByTestId("auto-plug-reply")).toBeDisabled()
    expect(screen.getByTestId("auto-plug-repost")).toBeDisabled()
    expect(screen.getByTestId("auto-plug-refused")).toHaveTextContent(/LinkedIn/)
  })

  test("while a delivery watches, a change saves on its own through the plug endpoint", async () => {
    const user = userEvent.setup()
    let body: unknown = null
    server.use(http.put(api("/api/posts/post-1/auto-plug"), async ({ request }) => {
      body = await request.json()
      return HttpResponse.json({
        id: "post-1", content: "hello", segments: [], status: "archived", is_thread: false,
        created_at: "2026-11-21T10:00:00Z", updated_at: "2026-11-21T10:00:00Z", event_date: "2026-11-21T10:00:00Z",
        media: [], plug_min_likes: 20, plug_window_minutes: 1440, plug_reply: "More here", plug_repost: false,
        auto_plug_runs: [{
          id: "run-1", delivery_kind: "scheduled", delivery_id: "sp-1", social_connection_id: "c-1", platform: "x",
          status: "watching", likes: 3, min_likes: 20, deadline_at: "2026-11-22T12:00:00Z",
          reply_status: "none", repost_status: "none",
        }],
      })
    }))
    const plug = { ...AUTO_PLUG_DEFAULT, reply: "More here" }
    const { onChange } = renderField({ value: plug, runs: [run()] })
    expect(screen.getByTestId("auto-plug-chip")).toHaveTextContent("Auto-plug · 3/10 likes")
    expect(screen.queryByTestId("auto-plug-save")).not.toBeInTheDocument()

    fireEvent.change(screen.getByTestId("auto-plug-likes"), { target: { value: "20" } })
    expect(onChange).not.toHaveBeenCalled()
    await user.click(screen.getByTestId("auto-plug-save"))

    await waitFor(() => expect(screen.getByTestId("auto-plug-chip")).toHaveTextContent("Auto-plug · 3/20 likes"))
    expect(body).toEqual({ plug_min_likes: 20, plug_window_minutes: 1440, plug_reply: "More here", plug_repost: false })
    expect(screen.queryByTestId("auto-plug-save")).not.toBeInTheDocument()
  })

  test("once it fired it is read-only and shows what it did", () => {
    renderField({
      value: { ...AUTO_PLUG_DEFAULT, reply: "More here", repost: true },
      runs: [run({ status: "fired", likesAtFire: 12, replyStatus: "done", replyUrl: "https://x.com/maker/status/9", repostStatus: "done" })],
    })
    expect(screen.getByTestId("auto-plug-likes")).toBeDisabled()
    expect(screen.getByTestId("auto-plug-reply")).toBeDisabled()
    expect(screen.queryByRole("button", { name: "Remove the Auto-plug" })).not.toBeInTheDocument()
    const chip = screen.getByTestId("auto-plug-chip")
    expect(chip).toHaveTextContent("Auto-plug sent")
    expect(chip).toHaveTextContent("reposted")
    expect(screen.getByRole("link", { name: "reply" })).toHaveAttribute("href", "https://x.com/maker/status/9")
  })
})

describe("AutoPlugChip", () => {
  test.each([
    [run({ status: "not_reached", likes: 7 }), "Auto-plug · 7/10 likes, not reached"],
    [run({ status: "failed", errorCode: "refused" }), "Auto-plug failed: the network refused it"],
    [run({ status: "failed", errorCode: "unconfirmed" }), "Auto-plug failed: couldn't confirm it went out — check the post"],
  ])("%#: says where the delivery stands", (value, text) => {
    renderWithProviders(<AutoPlugChip run={value} />)
    expect(screen.getByTestId("auto-plug-chip")).toHaveTextContent(text)
  })

  test("a canceled run shows nothing", () => {
    renderWithProviders(<AutoPlugChip run={run({ status: "canceled" })} />)
    expect(screen.queryByTestId("auto-plug-chip")).not.toBeInTheDocument()
  })

  test("a run whose post was deleted from the platform shows nothing, links included", () => {
    renderWithProviders(<AutoPlugChip run={run({ status: "fired", replyStatus: "done", replyUrl: "https://x.com/i/status/2", repostStatus: "done", deleted: true })} />)
    expect(screen.queryByTestId("auto-plug-chip")).not.toBeInTheDocument()
    expect(screen.queryByRole("link")).not.toBeInTheDocument()
  })
})

describe("the card's Published strip", () => {
  test("each copy shows its own delivery's Auto-plug", () => {
    const copy = (id: string) => ({
      kind: "scheduled" as const, id, socialConnectionId: "c-1", platform: "x", username: "maker", avatarUrl: null,
      publishedAt: "2026-11-21T10:00:00Z", platformPostUrl: null, createdVia: null, clientKind: null, clientLabel: null,
    })
    renderWithProviders(<PublishedDeliveries deliveries={[copy("sp-1"), copy("sp-2")]} plugRuns={[run({ status: "fired", repostStatus: "done" })]} />)
    const [first, second] = screen.getAllByTestId("published-delivery")
    expect(first).toHaveTextContent("Auto-plug sent· reposted")
    expect(second).not.toHaveTextContent("Auto-plug")
  })
})

describe("autoPlugToSave", () => {
  test("a plug with no action saves as none; the threshold is kept in range", () => {
    expect(autoPlugToSave({ ...AUTO_PLUG_DEFAULT, reply: "  " })).toBeNull()
    expect(autoPlugToSave({ ...AUTO_PLUG_DEFAULT, minLikes: 0, repost: true })).toEqual({ ...AUTO_PLUG_DEFAULT, minLikes: 1, repost: true })
  })
})

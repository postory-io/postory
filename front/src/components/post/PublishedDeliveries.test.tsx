/**
 * The Published card's strip: one line per copy that went out — when (the
 * viewer's time zone), how it went out, and a live link to it.
 */
import { IntlProvider } from "react-intl"
import { describe, expect, it } from "vitest"

import { transformPost, type BackendPost } from "@/services/posts"
import { backendPost } from "@/test/factories/backend"
import { renderWithProviders as render, screen, within } from "@/test/render"
import type { PublishedDelivery } from "@/types/post"
import { PublishedDeliveries, publishedVia } from "./PublishedDeliveries"

const AT = "2026-08-19T12:05:00Z"

function delivery(over: Partial<PublishedDelivery> = {}): PublishedDelivery {
  return {
    kind: "scheduled", id: "d1", socialConnectionId: "c1", platform: "x", username: "alice", avatarUrl: null,
    publishedAt: AT, platformPostUrl: "https://x.com/alice/status/1", createdVia: null, clientKind: null,
    clientLabel: null, publishedPartCount: 1, failureCode: null, ...over,
  }
}

const rows = () => screen.getAllByTestId("published-delivery")
const via = (row: HTMLElement) => within(row).queryByTestId("published-delivery-via")

describe("PublishedDeliveries", () => {
  // After "Delete from X" the card still said "Published"; only its link went.
  it("says a copy Postory deleted from its platform is deleted, with no link", () => {
    const post = transformPost(backendPost({
      published_deliveries: [{
        kind: "direct", id: "d1", social_connection_id: "c1", platform: "x", published_at: AT,
        platform_post_url: null, platform_deleted: true,
      }],
    } as Partial<BackendPost>))
    render(<PublishedDeliveries deliveries={post.publishedDeliveries ?? []} />)
    const [row] = rows()
    expect(within(row).getByTestId("published-delivery-deleted")).toHaveTextContent("Deleted from X")
    expect(within(row).queryByText(/^Published /)).toBeNull()
    expect(within(row).queryByTestId("published-delivery-link")).toBeNull()
  })

  it("says when each copy went out, in the viewer's time zone, and links to it in a new tab", () => {
    render(<PublishedDeliveries deliveries={[delivery()]} />)

    const when = new Intl.DateTimeFormat("en", {
      month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    }).format(new Date(AT))
    const [row] = rows()
    expect(within(row).getByText(`Published ${when}`)).toHaveAttribute("dateTime", AT)
    const link = within(row).getByTestId("published-delivery-link")
    expect(link).toHaveTextContent("View on X")
    expect(link).toHaveAttribute("href", "https://x.com/alice/status/1")
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
  })

  it("tells the time by the language's own clock, as the rest of the page", () => {
    const { unmount } = render(<PublishedDeliveries deliveries={[delivery()]} />)
    expect(rows()[0]).toHaveTextContent(/Published Aug \d+, \d{1,2}:05\s[AP]M/)
    unmount()
    render(<IntlProvider locale="de" messages={{ "published_card.published_at": "Am {date}" }} onError={() => {}}><PublishedDeliveries deliveries={[delivery()]} /></IntlProvider>)
    expect(rows()[0]).toHaveTextContent(/Am \d+\. Aug\., \d{1,2}:05/)
    expect(rows()[0]).not.toHaveTextContent(/[AP]M/)
  })

  it("says a TikTok upload went to the creator's inbox, with no link", () => {
    const post = transformPost(backendPost({
      published_deliveries: [{
        kind: "scheduled", id: "d1", social_connection_id: "c1", platform: "tiktok", published_at: AT,
        platform_post_url: null, tiktok_inbox: true,
      }],
    } as Partial<BackendPost>))
    render(<PublishedDeliveries deliveries={post.publishedDeliveries ?? []} />)
    const [row] = rows()
    expect(within(row).getByText(/^Sent to your TikTok inbox /)).toHaveAttribute("dateTime", AT)
    expect(within(row).queryByText(/^Published /)).toBeNull()
    expect(within(row).queryByTestId("published-delivery-link")).toBeNull()
  })

  it("shows no link for a copy with no live permalink", () => {
    render(<PublishedDeliveries deliveries={[delivery({ platformPostUrl: null })]} />)
    expect(screen.queryByTestId("published-delivery-link")).toBeNull()
  })

  it("badges each copy by how it went out", () => {
    render(
      <PublishedDeliveries
        deliveries={[
          delivery({ id: "a", kind: "scheduled", createdVia: null }),
          delivery({ id: "b", kind: "direct", createdVia: "web", platform: "threads" }),
          delivery({ id: "c", kind: "direct", createdVia: "mcp", clientKind: "ai_app", clientLabel: "Claude" }),
          delivery({ id: "d", kind: "scheduled", createdVia: "mcp", clientKind: "ai_app", clientLabel: "ChatGPT" }),
          delivery({ id: "e", kind: "direct", createdVia: "api" }),
          delivery({ id: "f", kind: "direct", createdVia: null }),
        ]}
      />,
    )

    const [scheduled, now, claude, chatgpt, api, legacy] = rows()
    expect(via(scheduled)).toHaveTextContent("Via scheduler")
    expect(via(now)).toHaveTextContent("Published now")
    expect(within(now).getByTestId("published-delivery-link")).toHaveTextContent("View on Threads")
    expect(via(claude)).toHaveTextContent("Claude")
    expect(via(chatgpt)).toHaveTextContent("ChatGPT")
    expect(via(api)).toHaveTextContent("API")
    // A direct row from before provenance was stamped: no badge rather than a wrong one.
    expect(via(legacy)).toBeNull()
  })
})

describe("PublishedDeliveries — a thread stopped part-way", () => {
  const stoppedCode = { failureCode: "ai_app_not_authorized", publishedPartCount: 1 }

  it("says so on the scheduled copy that stopped, from its own code", () => {
    render(<PublishedDeliveries deliveries={[delivery(stoppedCode), delivery({ id: "d2", publishedPartCount: 3 })]} />)
    const [stopped, clean] = rows()
    expect(within(stopped).getByTestId("published-delivery-stopped")).toHaveTextContent(
      "Stopped after 1 part: the AI agent that sent it may no longer publish.",
    )
    expect(within(clean).queryByTestId("published-delivery-stopped")).toBeNull()
  })

  it("says so on a Publish now copy that stopped, from the server's field", () => {
    const post = transformPost(
      backendPost({
        published_deliveries: [
          {
            kind: "direct", id: "t1", social_connection_id: "c1", platform: "x", published_at: AT,
            published_part_count: 2, failure_code: "ai_app_not_authorized",
          },
        ],
      } as Partial<BackendPost>),
    )
    render(<PublishedDeliveries deliveries={post.publishedDeliveries ?? []} />)
    expect(screen.getByTestId("published-delivery-stopped")).toHaveTextContent(
      "Stopped after 2 parts: the AI agent that sent it may no longer publish.",
    )
  })
})

describe("publishedVia", () => {
  it("counts a repeating post's copy as scheduled and an unknown direct writer as nothing", () => {
    expect(publishedVia({ kind: "scheduled", createdVia: "repeat" })).toBe("scheduled")
    expect(publishedVia({ kind: "direct", createdVia: "session" })).toBe("publish_now")
    expect(publishedVia({ kind: "direct", createdVia: "something_new" })).toBeNull()
    expect(publishedVia({ kind: "scheduled", createdVia: "api" })).toBe("agent")
  })
})

describe("transformPost", () => {
  it("maps the Published page's deliveries, and leaves the field off every other post", () => {
    const wire = {
      ...backendPost(),
      published_at: AT,
      published_deliveries: [{
        kind: "direct", id: "t1", social_connection_id: "c1", platform: "bluesky", username: "bob",
        avatar_url: null, published_at: AT, platform_post_url: "https://bsky.app/profile/bob/post/1",
        created_via: "mcp", client_kind: "ai_app", client_label: "ChatGPT",
      }],
    } as BackendPost

    expect(transformPost(wire).publishedDeliveries).toEqual([{
      kind: "direct", id: "t1", socialConnectionId: "c1", platform: "bluesky", username: "bob", avatarUrl: null,
      publishedAt: AT, platformPostUrl: "https://bsky.app/profile/bob/post/1", createdVia: "mcp",
      clientKind: "ai_app", clientLabel: "ChatGPT", publishedPartCount: 0, failureCode: null, displayName: null,
    }])
    expect(transformPost(backendPost() as BackendPost)).not.toHaveProperty("publishedDeliveries")
  })
})

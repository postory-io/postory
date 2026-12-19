/**
 * A one-account post in a host card (owner 11-24): the network's
 * own post — its body and media — until a click, then the editor; back to the
 * network's post when the editor loses focus.
 */
import { fireEvent, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { expect, it, vi } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import { makePostMedia } from "@/test/factories/posts"
import { renderWithAuth } from "@/test/render/auth"
import { ContentCard } from "./ContentCard"

it("LinkedIn reads as LinkedIn until clicked, then edits in place", async () => {
  const user = userEvent.setup()
  const onContentChange = vi.fn()
  renderWithAuth(
    <TooltipProvider>
      <ContentCard content="Hello LinkedIn" model={null} onGhostChange={vi.fn()} network="linkedin" onContentChange={onContentChange} bodyTestId="post-body" unsent />
    </TooltipProvider>,
    { referenceData: true },
  )
  expect(screen.queryByTestId("post-body")).not.toBeInTheDocument()
  expect(screen.getByText("now")).toBeInTheDocument()
  await user.click(screen.getByText("Hello LinkedIn"))
  const body = screen.getByTestId("post-body")
  expect(body).toHaveFocus()
  fireEvent.blur(body)
  expect(screen.queryByTestId("post-body")).not.toBeInTheDocument()
  expect(screen.getByTestId("network-card-text")).toHaveTextContent("Hello LinkedIn")
})

it("a read-only LinkedIn post never opens the editor", async () => {
  const user = userEvent.setup()
  renderWithAuth(
    <TooltipProvider>
      <ContentCard content="Published" model={null} onGhostChange={vi.fn()} network="linkedin" bodyTestId="post-body" />
    </TooltipProvider>,
    { referenceData: true },
  )
  await user.click(screen.getByText("Published"))
  expect(screen.queryByTestId("post-body")).not.toBeInTheDocument()
})

it("any network reads as its own post with its media until clicked", async () => {
  const user = userEvent.setup()
  const photo = makePostMedia({ id: "m1", publicUrl: "https://cdn.test/photo.jpg" })
  renderWithAuth(
    <TooltipProvider>
      <ContentCard content="Hello X" model={null} onGhostChange={vi.fn()} network="x" onContentChange={vi.fn()} bodyTestId="post-body" cardMedia={[photo]} />
    </TooltipProvider>,
    { referenceData: true },
  )
  const card = screen.getByTestId("network-post-card")
  expect(card).toHaveAttribute("data-network", "x")
  expect(card.querySelector("img[src='https://cdn.test/photo.jpg']")).not.toBeNull()
  expect(screen.queryByTestId("post-body")).not.toBeInTheDocument()
  await user.click(screen.getByText("Hello X"))
  expect(screen.getByTestId("post-body")).toHaveFocus()
})

/** A user message's documents: a row each, closed by default, its text read once on the first open. */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { MessageList } from "@/components/chat/MessageList";
import { getChatDocumentText } from "@/services/chatAttachments";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import { screen, userEvent, within } from "@/test/render";
import { backendIso } from "@/test/support/time";
import type { ChatDocument, ChatMessage } from "@/types/session";

vi.mock("@/components/chat/tips/useTipEngine", () => ({
  useTipEngine: () => ({ activeTip: null, tipInsertIndex: null, dismissTip: vi.fn() }),
}));

const TS = backendIso();
const doc = (id: string, extra: Partial<ChatDocument> = {}): ChatDocument => ({ id, n: 1, name: "brief.pdf", pages: 12, chars: 900, expired: false, ...extra });
const message = (documents: ChatDocument[], content = "summarise it"): ChatMessage => ({ type: "user", content, timestamp: TS, documents });
const textRoute = (respond: () => Response) => {
  let calls = 0;
  server.use(http.get(api("/api/chat-attachments/:id/text"), () => { calls += 1; return respond(); }));
  return () => calls;
};

describe("MessageDocuments", () => {
  it("shows each document's name and pages, closed until opened; reads its text once", async () => {
    const calls = textRoute(() => HttpResponse.json({ id: "d1", name: "brief.pdf", pages: 12, text: "Q3 plan\nShip the docs." }));
    renderWithAuth(<MessageList messages={[message([doc("d1"), doc("d2", { name: "notes.md", pages: null })])]} onLoadDocumentText={getChatDocumentText} />);

    const rows = screen.getAllByTestId("message-document");
    expect(rows[0]).toHaveTextContent(/^PDFbrief\.pdf12 pagesShow the text we read$/);
    expect(rows.map((row) => row.querySelector("svg[data-format]")?.getAttribute("data-format"))).toEqual(["pdf", "md"]);
    expect(rows[1]).toHaveTextContent(/^MDnotes\.mdShow the text we read$/);
    const toggle = within(rows[0]).getByRole("button", { name: "Show the text we read" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByTestId("message-document-text")).not.toBeInTheDocument();

    await userEvent.click(toggle);
    expect(await within(rows[0]).findByText(/Ship the docs\./)).toBeInTheDocument();
    expect(within(rows[0]).getByTestId("message-document-text")).toHaveTextContent(/^Q3 plan Ship the docs\.$/);
    const hide = within(rows[0]).getByRole("button", { name: "Hide the text" });
    expect(hide).toHaveAttribute("aria-expanded", "true");

    await userEvent.click(hide);
    expect(screen.queryByTestId("message-document-text")).not.toBeInTheDocument();
    await userEvent.click(within(rows[0]).getByRole("button", { name: "Show the text we read" }));
    expect(await within(rows[0]).findByText(/Ship the docs\./)).toBeInTheDocument();
    expect(calls()).toBe(1);
  });

  it("says when the text could not be read, and Try again reads it", async () => {
    let fail = true;
    textRoute(() => (fail ? HttpResponse.json({ detail: "Not found" }, { status: 404 }) : HttpResponse.json({ id: "d1", name: "brief.pdf", pages: 12, text: "Back again." })));
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    renderWithAuth(<MessageList messages={[message([doc("d1")])]} onLoadDocumentText={getChatDocumentText} />);

    await userEvent.click(screen.getByRole("button", { name: "Show the text we read" }));
    expect(await screen.findByText(/Couldn't load the text\./)).toBeInTheDocument();
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Back again.")).toBeInTheDocument();
    expect(screen.queryByText(/Couldn't load the text\./)).not.toBeInTheDocument();
    consoleError.mockRestore();
  });

  it("marks an expired document and offers no text", () => {
    renderWithAuth(<MessageList messages={[message([doc("d1", { expired: true })])]} onLoadDocumentText={getChatDocumentText} />);
    expect(screen.getByTestId("message-document")).toHaveTextContent(/^PDFbrief\.pdf12 pages· Expired$/);
    expect(screen.queryByRole("button", { name: "Show the text we read" })).not.toBeInTheDocument();
  });

  it("shows a sending message's documents as rows, never as photo tiles", () => {
    renderWithAuth(
      <MessageList
        messages={[]}
        pendingMessage={{ content: "", timestamp: TS, photos: [{ id: "d1", url: null, document: { name: "plan.docx", pages: null, chars: 400 } }] }}
      />,
    );
    expect(screen.getByTestId("message-document")).toHaveTextContent(/^DOCXplan\.docx$/);
    expect(screen.queryByTestId("message-photos")).not.toBeInTheDocument();
  });
});

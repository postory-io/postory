import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithProviders } from "@/test/render";

import { ReplyTargetLine } from "./ReplyTargetLine";

const target = {
  id: "1949000000000000001",
  url: "https://x.com/someone/status/1949000000000000001",
  author: "someone",
  text: "How are you getting that much reach without ads?",
};

describe("ReplyTargetLine", () => {
  it("names the handle being answered and links to the reply on X", () => {
    renderWithProviders(<ReplyTargetLine replyTo={target} />);

    const line = screen.getByTestId("reply-target-line");
    expect(line).toHaveTextContent("Replying to @someone");
    expect(line).toHaveTextContent("How are you getting that much reach without ads?");

    const link = screen.getByRole("link", { name: "View on X" });
    expect(link).toHaveAttribute("href", target.url);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("falls back to a generic label when the author is unknown", () => {
    renderWithProviders(<ReplyTargetLine replyTo={{ ...target, author: null }} />);

    expect(screen.getByTestId("reply-target-line")).toHaveTextContent(
      "Replying to a reply on X",
    );
  });

  it("caps the quoted third-party text instead of pasting the whole reply in", () => {
    const long = "a".repeat(300);
    renderWithProviders(<ReplyTargetLine replyTo={{ ...target, text: long }} />);

    expect(screen.getByTestId("reply-target-line").textContent).toContain(
      `${"a".repeat(140)}…`,
    );
    expect(screen.getByTestId("reply-target-line").textContent).not.toContain("a".repeat(141));
  });

  it("renders the quoted text as text, never as markup", () => {
    renderWithProviders(
      <ReplyTargetLine replyTo={{ ...target, text: "<img src=x onerror=alert(1)>" }} />,
    );

    const line = screen.getByTestId("reply-target-line");
    expect(line).toHaveTextContent("<img src=x onerror=alert(1)>");
    expect(line.querySelector("img")).toBeNull();
  });

  it("drops the link for a permalink that is not http(s), rather than rendering it", () => {
    const hostile = ["java", "script:alert(1)"].join("");
    renderWithProviders(<ReplyTargetLine replyTo={{ ...target, url: hostile }} />);

    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByTestId("reply-target-line")).toHaveTextContent("Replying to @someone");
  });

  it("compact: one line with the handle, no quoted text and no link", () => {
    // The calendar's form — a mini post card is two lines tall inside a month
    // cell and its whole body is a click target.
    renderWithProviders(<ReplyTargetLine compact replyTo={target} />);

    const line = screen.getByTestId("reply-target-line");
    expect(line).toHaveTextContent("Replying to @someone");
    expect(line.textContent).not.toContain("reach without ads");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("compact: keeps the generic label when the author is unknown", () => {
    renderWithProviders(<ReplyTargetLine compact replyTo={{ ...target, author: null }} />);

    expect(screen.getByTestId("reply-target-line")).toHaveTextContent(
      "Replying to a reply on X",
    );
  });

  it("renders nothing for a post that is not a reply", () => {
    const { container } = renderWithProviders(<ReplyTargetLine replyTo={null} />);

    expect(screen.queryByTestId("reply-target-line")).not.toBeInTheDocument();
    expect(container).toBeEmptyDOMElement();
  });
});

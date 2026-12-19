import { describe, it, expect } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { UserAvatar } from "./UserAvatar";

describe("UserAvatar", () => {
  it("falls back to initials when the image fails to load", () => {
    render(<UserAvatar src="https://pbs.twimg.com/dead.jpg" alt="Ann" initials="A" />);
    fireEvent.error(screen.getByAltText("Ann"));
    expect(screen.queryByAltText("Ann")).toBeNull();
    expect(screen.getByText("A")).toBeTruthy();
  });

  it("renders initials without a src", () => {
    render(<UserAvatar alt="Ann" initials="A" />);
    expect(screen.getByText("A")).toBeTruthy();
  });
});

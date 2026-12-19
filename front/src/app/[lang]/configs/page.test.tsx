import { redirect } from "next/navigation";
import { describe, expect, it } from "vitest";
import ConfigsPage from "./page";

describe("former Setup bookmarks", () => {
  it.each([
    [{}, "/settings/ai-instructions"],
    [{ tab: "feeds", from: "email" }, "/settings/feeds?tab=feeds&from=email"],
    [{ tab: "ai-instructions", tag: ["a", "b"] }, "/settings/ai-instructions?tab=ai-instructions&tag=a&tag=b"],
  ])("keeps its section and query", async (values, destination) => {
    await ConfigsPage({ searchParams: Promise.resolve(values) });
    expect(redirect).toHaveBeenCalledWith(destination);
  });
});

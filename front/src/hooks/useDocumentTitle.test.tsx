/**
 * The hook writes only into a <title> React already has in <head>.
 * `document.title = …` with none there creates one; React's own then lands
 * beside it — two <title>s, seen on the /settings → /settings/general redirect.
 */
import { act, render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useDocumentTitle } from "@/hooks/useDocumentTitle";

function Title({ title }: { title: string }) {
  useDocumentTitle(title);
  return null;
}

/** The streamed metadata <title> arriving: React inserts its own node. */
function reactInsertsTitle(text: string) {
  const el = document.createElement("title");
  el.appendChild(document.createTextNode(text));
  document.head.appendChild(el);
}

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  document.head.querySelectorAll("title").forEach((el) => el.remove());
});

describe("useDocumentTitle", () => {
  it("creates no <title> while <head> has none, then holds React's when it comes", async () => {
    const { unmount } = render(<Title title="Налаштування | Postory" />);
    await flush();
    expect(document.head.querySelectorAll("title")).toHaveLength(0);

    act(() => reactInsertsTitle("Keep your X & Threads healthy | Postory"));
    await flush();
    expect(document.head.querySelectorAll("title")).toHaveLength(1);
    expect(document.title).toBe("Налаштування | Postory");
    unmount();
  });

  it("rewrites an existing <title> in place", async () => {
    reactInsertsTitle("Keep your X & Threads healthy | Postory");
    const { unmount } = render(<Title title="Налаштування | Postory" />);
    await flush();
    expect(document.head.querySelectorAll("title")).toHaveLength(1);
    expect(document.title).toBe("Налаштування | Postory");
    unmount();
  });

  it("holds a title the browser reads back with its whitespace collapsed, without rewriting it forever", async () => {
    // An untitled chat's name: its first message cut at 80 characters, here after a space.
    const name = "Save a skill called 'Question close': end every post with a short open question to the reader.".slice(0, 80);
    reactInsertsTitle("AI social media manager | Postory");
    const native = Object.getOwnPropertyDescriptor(Document.prototype, "title")!;
    let writes = 0;
    const setter = vi.spyOn(document, "title", "set").mockImplementation(function (this: Document, value: string) {
      // Before the fix each write fired the observer again: stop the loop so the test fails, not hangs.
      if (++writes > 20) throw new Error("document.title rewritten in a loop");
      native.set!.call(this, value);
    });
    const { unmount } = render(<Title title={`${name} | Postory`} />);
    await flush();
    await flush();
    expect(writes).toBeLessThanOrEqual(2);
    expect(document.title).toBe("Save a skill called 'Question close': end every post with a short open question | Postory");
    unmount();
    setter.mockRestore();
  });
});

/**
 * The guard as the served page runs it, against Chrome's translator: its DOM steps, read from
 * Google's own element.js on /pricing — the class on <html> first, then for each text a <font>
 * before it and the text removed, through the browser's own methods, not the page's patched ones.
 */
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { TRANSLATED_DOM_GUARD_SCRIPT } from "./translatedDomGuard";

const { insertBefore, removeChild } = Node.prototype;
const settle = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 0))));

/** Every text under `root` in its `<font><font>`, marked so the test sees what the person sees. */
async function translate(root: Node): Promise<void> {
  document.documentElement.classList.add("translated-ltr");
  await settle();
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const texts: Text[] = [];
  while (walker.nextNode()) texts.push(walker.currentNode as Text);
  for (const text of texts) {
    if (!text.data.trim() || text.parentElement?.closest("font")) continue;
    const outer = document.createElement("font");
    const inner = document.createElement("font");
    inner.textContent = `«${text.data}»`;
    insertBefore.call(outer, inner, null);
    insertBefore.call(text.parentNode!, outer, text);
    removeChild.call(text.parentNode!, text);
  }
  await settle();
}

beforeAll(() => {
  new Function(TRANSLATED_DOM_GUARD_SCRIPT)();
});
beforeEach(() => document.documentElement.classList.remove("translated-ltr"));
afterEach(cleanup);

describe("a page the browser translates", () => {
  it("shows a text that changes beside another node", async () => {
    const Pay = ({ price }: { price: string }) => (
      <button>
        <i />
        {`Pay ${price} and start`}
      </button>
    );
    const { container, rerender } = render(<Pay price="" />);
    await translate(container);
    rerender(<Pay price="$29.99" />);
    await settle();
    expect(container.textContent).toBe("Pay $29.99 and start");
    rerender(<Pay price="$49.99" />);
    await settle();
    expect(container.textContent).toBe("Pay $49.99 and start");
  });

  it("drops a deleted text's translation", async () => {
    const Step = ({ confirming }: { confirming: boolean }) =>
      confirming ? (
        <div>
          <i />
          Confirming your plan…
        </div>
      ) : (
        <div>
          <p>Choose a plan</p>
        </div>
      );
    const { container, rerender } = render(<Step confirming />);
    await translate(container);
    rerender(<Step confirming={false} />);
    await settle();
    expect(container.textContent).toBe("Choose a plan");
  });

  it("puts a new node where it belongs, not at the end", async () => {
    const Line = ({ bold }: { bold: boolean }) => (
      <p>
        {bold && <b>3 channels</b>}
        {" and posts"}
        <i>end</i>
      </p>
    );
    const { container, rerender } = render(<Line bold={false} />);
    await translate(container);
    rerender(<Line bold />);
    await settle();
    expect(container.textContent).toBe("3 channels« and posts»«end»");
  });

  it("leaves a page showing its original again to React", async () => {
    const Count = ({ n }: { n: number }) => (
      <p>
        <i />
        {`${n} credits`}
      </p>
    );
    const { container, rerender } = render(<Count n={1} />);
    const text = container.querySelector("p")!.lastChild as Text;
    await translate(container);
    const font = container.querySelector("font")!;
    insertBefore.call(font.parentNode!, text, font);
    removeChild.call(font.parentNode!, font);
    document.documentElement.classList.remove("translated-ltr");
    rerender(<Count n={2} />);
    await settle();
    expect(container.textContent).toBe("2 credits");
  });
});

it("never throws and never lies about a node something else moved", () => {
  const [parent, other, child, reference] = Array.from({ length: 4 }, () => document.createElement("div"));
  other.append(child, reference);
  expect(parent.removeChild(child)).toBe(child);
  expect(child.parentNode).toBeNull();
  parent.insertBefore(child, reference);
  expect(child.parentNode).toBe(parent);
});

"use client";

import { useEffect } from "react";

/**
 * Holds `document.title` on a client-chosen string — the localized title of a
 * signed-in surface whose server `metadata.title` can only be English.
 *
 * Setting it once in an effect does not hold. Next streams the route's metadata
 * `<title>` as a React 19 hoistable, and when it commits React writes the
 * server text into that node (`setInitialProperties` → `setTextContent`) AFTER
 * the page's effects have run — measured on /welcome: our uk title at t=453 ms,
 * the English one back at t=457 ms. A client navigation commits it again. So
 * the hook watches `<head>` and puts its title back whenever anything else
 * writes one; the observer runs as a microtask, before the next paint.
 *
 * One observer for the module, one title in force: the most recently mounted
 * caller's. Two callers each re-asserting their own would rewrite each other
 * forever.
 */
const stack: { title: string }[] = [];
let observer: MutationObserver | null = null;

/**
 * `title` as `document.title` reads it back: the browser strips and collapses its
 * ASCII whitespace. Held raw, a title with a double or edge space never matched
 * (a chat named by its first 80 characters, cut after a space: "… question  |
 * Postory"), so each rewrite fired the observer again — a microtask loop that
 * froze the tab.
 */
function asRead(title: string): string {
  return title.replace(/[\t\n\f\r ]+/g, " ").replace(/^ | $/g, "");
}

function assert(): void {
  const top = stack[stack.length - 1];
  if (!top || document.title === top.title) return;
  // Only rewrite a <title> React already has in <head>. Writing `document.title`
  // with none there creates one, and React then inserts its own beside it — two
  // <title>s (seen on the /settings → /settings/general redirect). React's
  // insert fires the observer again, and that call writes into its node.
  if (!document.head.querySelector("title")) return;
  document.title = top.title;
}

export function useDocumentTitle(title: string): void {
  useEffect(() => {
    const entry = { title: asRead(title) };
    stack.push(entry);
    if (!observer) {
      observer = new MutationObserver(assert);
      observer.observe(document.head, { childList: true, subtree: true, characterData: true });
    }
    assert();
    return () => {
      stack.splice(stack.indexOf(entry), 1);
      if (stack.length === 0) {
        observer?.disconnect();
        observer = null;
      } else {
        assert();
      }
    };
  }, [title]);
}

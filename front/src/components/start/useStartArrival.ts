"use client";

import { useEffect, useRef } from "react";
import { useSearchParams } from "next/navigation";

import { parseStudioEntry, parseStudioPrompt, type StudioEntrySource } from "@/components/studio/studioEntry";
import { withSkillSlugs } from "@/components/skills/skillText";
import { captureWhenReady } from "@/lib/analyticsReady";

import { POST_FORMAT_SLUG, peekHomePrefillEntry } from "./homePrefill";
import { takeStartDraft } from "./startDraft";

/**
 * The start page's arrival parameters: `?from=` and `?prompt=` (old `/studio`
 * links reach `/app` with their query by the `/studio` → `/app` redirect).
 *
 * Where this visit came from (`?from=home|welcome`, whitelisted):
 * counted once as `studio_entry`, kept for the page's life so the first send
 * carries it as `entry_from` (the returned ref), then stripped from the URL so
 * a refresh neither re-counts it nor shows it.
 *
 * Stripped with history.replaceState, not router.replace: the page is
 * prerendered static, and after a HARD load of it with a query (a direct open,
 * a refresh) Next 16.2's router ignores every replace/push to the same route —
 * the URL would keep ?from= and each refresh re-count the entry. Next
 * patches replaceState to sync its router (useSearchParams, its canonical URL,
 * its history state) — but installs that patch in the app router's own effect,
 * which runs AFTER this child effect in the hydration commit. Called
 * synchronously there, the unpatched replaceState left the router on ?from=
 * and its next history write put it back; a timeout runs after the commit, on
 * the patched one. Other query params and the hash stay.
 *
 * `?prompt=` (a Profile Audit fix's action): handed to `onPrompt`
 * once on arrival, which seeds the composer — focused, caret at the end, never
 * sent — and is stripped with `from`. Held until the user is loaded: before that the page renders no
 * composer to focus.
 *
 * Back from the checkout page (`?credits=`, paid or cancelled; useCreditPurchaseReturn
 * strips it): the message the user had typed before "Buy credits" goes back the
 * same way (startDraft), as their own `typed` words. The param is read at the first render:
 * the user may load after the return hook has stripped it.
 *
 * A free tool's CTA (homePrefill), when no draft or ?prompt= came
 * with this visit: the visitor's text goes in the
 * composer after `/fix-format` (the Fix & Format skill picked, as a `/` pick does),
 * never sent; a site example's "Try this prompt" (mode post, image or video)
 * puts its prompt in as written, never sent. It stays stashed until a send from Home clears it
 * (`clearHomePrefill`) or it is a day old: the verify round trip opens Home in
 * a new tab while the first one stays open, and each tab must still find it.
 */
export function useStartArrival({ hasUser, onPrompt }: { hasUser: boolean; onPrompt: (prompt: string, typed?: boolean) => void }) {
  const searchParams = useSearchParams();
  const entryFromRef = useRef<StudioEntrySource | null>(null);
  const promptSeededRef = useRef(false);
  const rawEntryFrom = searchParams.get("from");
  const rawPrompt = searchParams.get("prompt");
  const creditsReturnRef = useRef(searchParams.get("credits") !== null);
  useEffect(() => {
    if (!hasUser || !creditsReturnRef.current) return;
    creditsReturnRef.current = false;
    // Never taken for nothing: a draft no seed uses stays saved.
    if (promptSeededRef.current) return;
    const draft = takeStartDraft();
    if (draft) {
      promptSeededRef.current = true;
      onPrompt(draft, true);
    }
    // onPrompt only writes state through stable setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasUser]);
  useEffect(() => {
    const from = parseStudioEntry(rawEntryFrom);
    const prompt = hasUser ? parseStudioPrompt(rawPrompt) : null;
    if (!from && !prompt) return;
    if (from && entryFromRef.current === null) {
      entryFromRef.current = from;
      captureWhenReady("studio_entry", { from });
    }
    if (prompt && !promptSeededRef.current) {
      promptSeededRef.current = true;
      onPrompt(prompt);
    }
    const strip = window.setTimeout(() => {
      const url = new URL(window.location.href);
      const consumed = [from && "from", prompt && "prompt"].filter(
        (key): key is string => !!key && url.searchParams.has(key),
      );
      if (consumed.length === 0) return;
      for (const key of consumed) url.searchParams.delete(key);
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    }, 0);
    return () => window.clearTimeout(strip);
    // onPrompt only writes state through stable setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rawEntryFrom, rawPrompt, hasUser]);
  // Last, and only when nothing above seeded the composer: an explicit source (the
  // Checkout-return draft, then a ?prompt= link) wins over a free tool's stash,
  // which then stays for a later Home visit. Effects run in this order in one commit.
  useEffect(() => {
    if (!hasUser || promptSeededRef.current || parseStudioPrompt(rawPrompt)) return;
    const stash = peekHomePrefillEntry();
    if (!stash) return;
    promptSeededRef.current = true;
    // A free tool's post gets Fix & Format; a site example's prompt goes in as written.
    onPrompt(stash.mode === "format" ? withSkillSlugs(stash.text, [POST_FORMAT_SLUG]) : stash.text);
    // onPrompt only writes state through stable setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasUser, rawPrompt]);
  return entryFromRef;
}
